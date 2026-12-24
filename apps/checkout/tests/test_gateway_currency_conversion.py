from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.checkout.services.currency import checkout_currency
from apps.checkout.services.quote import CheckoutUnavailable
from apps.marketplace.commerce_policies import CurrencyListViewSet
from apps.marketplace.models import CurrencyConversionSettings, CurrencyRate
from apps.payments.models import PaymentProvider
from apps.payments.services.processor import _provider_supports_order
from apps.storefront.models import StorefrontBranding

pytestmark = pytest.mark.django_db


def setup_conversion(enabled=True, checkout_enabled=True):
    StorefrontBranding.objects.update_or_create(pk=1, defaults={"currency": "USD"})
    CurrencyConversionSettings.objects.update_or_create(
        pk=1, defaults={"enabled": enabled}
    )
    CurrencyRate.objects.create(
        base_currency="USD",
        code="INR",
        name="Indian rupee",
        symbol="INR",
        rate="83.25",
        is_active=True,
        checkout_enabled=checkout_enabled,
        decimal_places=2,
    )


def pricing():
    return {
        "currency": "USD",
        "lines": [
            {
                "item_id": "item",
                "unit_price": "10.00",
                "subtotal": "20.00",
                "promotion_discount": "2.00",
                "coupon_discount": "1.00",
                "tax": "1.70",
                "total": "18.70",
            }
        ],
        "subtotal": "20.00",
        "item_discount": "2.00",
        "coupon_discount": "1.00",
        "total_discount": "3.00",
        "tax": "1.70",
        "grand_total": "18.70",
    }


def test_enabled_conversion_uses_saved_rate_and_makes_inr_gateway_eligible():
    setup_conversion()
    snapshot, _ = checkout_currency(pricing(), [], "INR", "online", {})
    assert snapshot["currency"] == "INR"
    assert Decimal(snapshot["grand_total"]) == Decimal("1556.78")
    assert Decimal(snapshot["exchange"]["rate"]) == Decimal("83.25")
    assert snapshot["base_pricing"]["currency"] == "USD"
    gateway = PaymentProvider(
        adapter_code="razorpay",
        configuration={
            "supported_countries": ["IN"],
            "supported_currencies": ["INR"],
        },
    )
    assert not _provider_supports_order(
        gateway,
        SimpleNamespace(currency="USD", address_snapshot={"country_code": "IN"}),
    )
    assert _provider_supports_order(
        gateway,
        SimpleNamespace(
            currency=snapshot["currency"], address_snapshot={"country_code": "IN"}
        ),
    )


def test_conversion_off_hides_rates_and_rejects_alternate_currency():
    setup_conversion(enabled=False)
    assert not CurrencyListViewSet().get_queryset().exists()
    original = pricing()
    snapshot = deepcopy(original)
    with pytest.raises(CheckoutUnavailable, match="Currency conversion is disabled"):
        checkout_currency(snapshot, [], "INR", "online", {})
    assert snapshot == original


def test_display_only_rate_cannot_be_used_for_payment_conversion():
    setup_conversion(checkout_enabled=False)
    with pytest.raises(CheckoutUnavailable, match="checkout currency is not enabled"):
        checkout_currency(pricing(), [], "INR", "online", {})
