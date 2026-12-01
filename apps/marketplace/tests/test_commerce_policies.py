from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.carts.services.pricing import calculate_cart_total
from apps.checkout.services.quote import create_checkout_quote
from apps.marketplace.commerce_policies import funding_bonus
from apps.marketplace.models import (
    BusinessSettings,
    CurrencyRate,
    FundingBonusCampaign,
    Referral,
)
from apps.marketplace.referrals import attach_referral
from apps.orders.services.creation import create_order_from_quote
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


def test_scheduled_bonus_cap_currency_window_and_fallback():
    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    config.wallet_topup_bonus_percent = 2
    config.save()
    now = timezone.now()
    campaign = FundingBonusCampaign.objects.create(
        name="Welcome bonus",
        currency="INR",
        bonus_type="percentage",
        value=10,
        minimum_amount=500,
        maximum_bonus=75,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=1),
    )
    assert funding_bonus(Decimal(1000), "INR") == 75
    assert funding_bonus(Decimal(200), "INR") == 4
    assert funding_bonus(Decimal(1000), "USD") == 20
    assert funding_bonus(Decimal(1000), "INR", campaign.ends_at) == 20


def test_display_currency_conversion_keeps_checkout_currency():
    CurrencyRate.objects.create(
        base_currency="INR",
        code="USD",
        name="US dollar",
        symbol="$",
        rate="0.012345",
        decimal_places=2,
    )
    response = APIClient().get(
        "/api/v1/marketplace/currency-quote/", {"currency": "USD", "amount": "100"}
    )
    assert response.status_code == 200
    assert response.data["data"]["amount"] == "1.23"
    assert response.data["data"]["checkout_currency"] == "INR"
    assert (
        APIClient()
        .get(
            "/api/v1/marketplace/currency-quote/", {"currency": "USD", "amount": "NaN"}
        )
        .status_code
        == 400
    )


def test_referral_discount_is_snapshotted_and_consumed_once():
    data = build_order_setup()
    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    config.referral_enabled = True
    config.referral_customer_discount_type = "percentage"
    config.referral_customer_discount_value = 10
    config.save()
    baseline = calculate_cart_total(data["cart"])
    referral = attach_referral(
        customer=data["customer"], referrer_id=data["sellers"][0].pk
    )
    pricing = calculate_cart_total(data["cart"])
    assert pricing["total_discount"] == (
        baseline["subtotal"] * Decimal("0.1")
    ).quantize(Decimal("0.01"))
    assert (
        sum(line["promotion_discount"] for line in pricing["lines"])
        == pricing["total_discount"]
    )
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    order, _ = create_order_from_quote(
        user=data["customer"], quote_id=quote.pk, idempotency_key="referral-checkout"
    )
    referral.refresh_from_db()
    assert referral.discount_order_id == order.pk
    assert Referral.objects.filter(discount_order=order).count() == 1
    assert (
        create_order_from_quote(
            user=data["customer"],
            quote_id=quote.pk,
            idempotency_key="referral-checkout",
        )[0].pk
        == order.pk
    )
