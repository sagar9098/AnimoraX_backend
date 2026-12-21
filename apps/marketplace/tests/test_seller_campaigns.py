from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import User
from apps.checkout.models import CheckoutQuote
from apps.marketplace.customer_segments import campaign_users
from apps.marketplace.models import Broadcast, CurrencyConversionSettings
from apps.marketplace.notifications import process_broadcasts
from apps.marketplace.seller_campaigns import (
    SellerCampaignReviewViewSet,
    SellerCampaignViewSet,
    seller_customers,
)
from apps.orders.models import Order, SellerOrder
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    for name in ("customer", "seller"):
        Group.objects.get_or_create(name=name)
    data = build_order_setup()
    totals = dict(
        subtotal=100, discount_total=0, tax_total=0, shipping_total=0, grand_total=100
    )
    quote = CheckoutQuote.objects.create(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        address_snapshot={"city": "Indore"},
        pricing_snapshot={},
        currency="USD",
        payment_method="cod",
        expires_at=timezone.now() + timedelta(hours=1),
        **totals,
    )
    order = Order.objects.create(
        user=data["customer"],
        checkout_quote=quote,
        idempotency_key="seller-campaign-test",
        status="delivered",
        currency="USD",
        address_snapshot={"city": "Indore"},
        pricing_snapshot={},
        payment_method="cod",
        **totals,
    )
    seller = data["sellers"][0]
    warehouse = data["inventories"][0].warehouse
    SellerOrder.objects.create(
        order=order,
        seller=seller,
        warehouse=warehouse,
        status="delivered",
        merchandise_subtotal=100,
        discount_total=0,
        tax_total=0,
        shipping_total=0,
        grand_total=100,
    )
    return data


def request(view, action, user, method="get", data=None, pk=None):
    req = getattr(APIRequestFactory(), method)("/", data=data or {}, format="json")
    force_authenticate(req, user)
    return view.as_view({method: action})(req, **({"pk": str(pk)} if pk else {}))


def payload():
    return {
        "subject": "Store sale",
        "body": "New collection",
        "channel": "in_app",
        "scheduled_at": (timezone.now() - timedelta(minutes=1)).isoformat(),
    }


def test_store_customer_isolation_and_city_filters(setup):
    first, second = setup["sellers"]
    assert list(seller_customers(first.pk).values_list("pk", flat=True)) == [
        setup["customer"].pk
    ]
    assert not seller_customers(second.pk).exists()
    assert seller_customers(first.pk, {"cities": ["indore"]}).exists()
    assert not seller_customers(first.pk, {"cities": ["Mumbai"]}).exists()


def test_seller_cannot_selfapprove_or_read_other_store_campaign(setup):
    seller, other = setup["sellers"]
    response = request(
        SellerCampaignViewSet,
        "create",
        seller,
        "post",
        {**payload(), "approved": True, "is_active": True, "seller": str(other.pk)},
    )
    assert response.status_code == 201
    row = Broadcast.objects.get()
    assert row.seller == seller and not row.approved and not row.is_active
    assert process_broadcasts() == 0
    assert (
        request(SellerCampaignViewSet, "retrieve", other, pk=row.pk).status_code == 404
    )
    assert (
        request(
            SellerCampaignReviewViewSet, "approve", seller, "post", pk=row.pk
        ).status_code
        == 403
    )


def test_admin_approval_and_seller_pause(setup):
    seller = setup["sellers"][0]
    request(SellerCampaignViewSet, "create", seller, "post", payload())
    row = Broadcast.objects.get()
    admin = User.objects.create_superuser(
        email="seller-review@example.test", password="Synthetic-only-123!"
    )
    assert (
        request(
            SellerCampaignReviewViewSet, "approve", admin, "post", pk=row.pk
        ).status_code
        == 200
    )
    row.refresh_from_db()
    assert row.approved and row.is_active
    assert list(campaign_users(row).values_list("pk", flat=True)) == [
        setup["customer"].pk
    ]
    assert (
        request(
            SellerCampaignViewSet,
            "partial_update",
            seller,
            "patch",
            {"body": "changed"},
            row.pk,
        ).status_code
        == 400
    )
    assert (
        request(SellerCampaignViewSet, "pause", seller, "post", pk=row.pk).status_code
        == 200
    )
    row.refresh_from_db()
    assert not row.is_active


def test_cannot_target_other_store_customers(setup):
    other = setup["sellers"][1]
    response = request(
        SellerCampaignViewSet,
        "create",
        other,
        "post",
        {**payload(), "recipient_ids": [str(setup["customer"].pk)]},
    )
    assert response.status_code == 400


def test_disabled_currency_blocks_seller_report_conversion(setup):
    from unittest.mock import patch

    from apps.finance.services import FinanceError, seller_report

    CurrencyConversionSettings.objects.create(pk=1, enabled=False)
    with patch("apps.finance.services.get_store_currency", return_value="USD"):
        with pytest.raises(FinanceError, match="disabled"):
            seller_report(seller=setup["sellers"][0], report_currency="EUR")


def test_disabled_seller_suppresses_queued_delivery(setup):
    from apps.engagement.delivery import process_notification
    from apps.engagement.models import NotificationPreference
    from apps.marketplace.models import BroadcastDelivery

    NotificationPreference.objects.create(
        user=setup["customer"], channels={"in_app": {"recommendations": True}}
    )
    seller = setup["sellers"][0]
    row = Broadcast.objects.create(
        seller=seller,
        approved=True,
        is_active=True,
        audience="customers",
        preference_category="recommendations",
        **payload(),
    )
    assert process_broadcasts() == 1
    notification = BroadcastDelivery.objects.get(broadcast=row).notification
    seller.is_active = False
    seller.save()
    assert process_notification(notification.pk).status == "pending"
