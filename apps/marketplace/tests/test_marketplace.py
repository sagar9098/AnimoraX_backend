from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import SellerProfile, User
from apps.carts.services.pricing import calculate_cart_total
from apps.finance.services import create_adjustment, create_settlement
from apps.marketplace.models import (
    BusinessSettings,
    ContentPage,
    Wallet,
    WalletEntry,
    WholesalePrice,
)
from apps.marketplace.wallets import wallet_change
from apps.orders.models import Order
from apps.orders.tests.factories import build_order_setup
from apps.promotions.models import Coupon

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    data = build_order_setup()
    admin = User.objects.create_superuser(
        email="market-admin@example.com", password="test-password"
    )
    client = APIClient()
    client.force_authenticate(admin)
    data["admin"] = admin
    data["admin_client"] = client
    data["config"] = BusinessSettings.objects.create(pk=1)
    data["customer"] = data["client"].handler._force_user
    return data


def place(setup, method):
    quote = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": method},
        format="json",
    )
    assert quote.status_code == 201, quote.json()
    result = setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote.json()["data"]["id"],
            "idempotency_key": f"market-order-{method}",
        },
        format="json",
    )
    assert result.status_code == 201, result.json()
    return Order.objects.get(pk=result.json()["data"]["id"])


def test_business_settings_require_owner_and_enforce_checkout(setup):
    url = "/api/v1/admin/marketplace/business/"
    assert (
        setup["client"].patch(url, {"cod_enabled": False}, format="json").status_code
        == 403
    )
    assert (
        setup["admin_client"]
        .patch(url, {"cod_enabled": False}, format="json")
        .status_code
        == 200
    )
    response = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "cod"},
        format="json",
    )
    assert response.status_code == 400
    public = setup["client"].get("/api/v1/marketplace/config/").json()["data"]
    assert public["cod_enabled"] is False and "minimum_withdrawal" not in public


def test_wallet_purchase_refund_and_idempotency(setup):
    setup["config"].wallet_enabled = True
    setup["config"].save()
    customer = setup["customer"]
    for _ in range(2):
        wallet_change(
            user=customer,
            currency="INR",
            amount=Decimal("1000"),
            kind="adjustment",
            reference="initial-credit",
            reason="Test credit",
        )
    assert Wallet.objects.get(user=customer).balance == 1000
    order = place(setup, "wallet")
    assert order.status == "confirmed" and order.payment.status == "captured"
    balance = Wallet.objects.get(user=customer).balance
    assert balance == Decimal("1000") - order.grand_total
    # Reading an order must never refund it.
    assert setup["client"].get(f"/api/v1/orders/{order.id}/").status_code == 200
    assert Wallet.objects.get(user=customer).balance == balance
    for _ in range(2):
        response = setup["client"].post(
            f"/api/v1/orders/{order.id}/cancel/",
            {"reason": "Customer changed plans"},
            format="json",
        )
        assert response.status_code == 200, response.json()
    assert Wallet.objects.get(user=customer).balance == 1000
    assert WalletEntry.objects.filter(kind="cancellation").count() == 1


def test_wallet_insufficient_balance_rolls_back_order(setup):
    setup["config"].wallet_enabled = True
    setup["config"].save()
    quote = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "wallet"},
        format="json",
    )
    result = setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote.json()["data"]["id"],
            "idempotency_key": "insufficient",
        },
        format="json",
    )
    assert result.status_code == 400, result.json()
    assert not Order.objects.exists()


def test_seller_coupon_does_not_discount_another_seller(setup):
    from apps.carts.models import Cart

    cart = Cart.objects.get(user=setup["customer"], status="active")
    cart.coupon = Coupon.objects.create(
        code="SELLER10",
        name="Seller coupon",
        seller=setup["sellers"][0],
        discount_type="percentage",
        value=10,
    )
    cart.save()
    pricing = calculate_cart_total(cart)
    for line in pricing["lines"]:
        if line["item"].variant.product.seller_id == setup["sellers"][0].id:
            assert line["coupon_discount"] == line["net_before_coupon"] / 10
        else:
            assert line["coupon_discount"] == 0


def test_wholesale_policy_and_closed_store(setup):
    from apps.carts.models import Cart
    from apps.marketplace.models import StoreSettings

    cart = Cart.objects.get(user=setup["customer"], status="active")
    item = cart.items.first()
    WholesalePrice.objects.create(
        variant=item.variant, minimum_quantity=1, unit_price=20
    )
    assert calculate_cart_total(cart)["lines"][0]["unit_price"] != 20
    setup["config"].wholesale_enabled = True
    setup["config"].save()
    assert calculate_cart_total(cart)["lines"][0]["unit_price"] == 20
    StoreSettings.objects.create(
        seller=item.variant.product.seller, temporary_closed=True
    )
    response = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "cod"},
        format="json",
    )
    assert response.status_code == 400


def test_content_publication_schedule_and_blog_switch(setup):
    ContentPage.objects.create(
        title="Draft", slug="draft", body="Private", published=False
    )
    ContentPage.objects.create(
        title="Future",
        slug="future",
        body="Later",
        published=True,
        publish_at=timezone.now() + timedelta(days=1),
    )
    ContentPage.objects.create(
        title="Public", slug="public", body="Visible", kind="blog", published=True
    )
    url = "/api/v1/marketplace/content/"
    assert setup["client"].get(url + "draft/").status_code == 404
    assert setup["client"].get(url + "future/").status_code == 404
    assert setup["client"].get(url + "public/").status_code == 200
    setup["config"].blog_enabled = False
    setup["config"].save()
    assert setup["client"].get(url + "public/").status_code == 404


def test_chat_messages_are_scoped_to_participants(setup):
    seller = setup["sellers"][0]
    SellerProfile.objects.create(
        user=seller,
        store_name="Store",
        store_slug="store",
        legal_name="Store",
        tax_identifier="GST",
        kyc_status="approved",
    )
    response = setup["client"].post(
        "/api/v1/marketplace/messages/start/", {"seller": str(seller.id)}, format="json"
    )
    assert response.status_code == 200, response.json()
    url = f"/api/v1/marketplace/messages/{response.json()['data']['id']}/messages/"
    assert (
        setup["client"]
        .post(url, {"body": "Hello", "sender": str(seller.id)}, format="json")
        .status_code
        == 200
    )
    client = APIClient()
    client.force_authenticate(setup["sellers"][1])
    assert client.get(url).status_code == 404
    client.force_authenticate(seller)
    message = client.get(url).json()["data"]["results"][0]
    assert message["sender"] == str(setup["customer"].id)
    assert message["read_at"] is not None


def test_partial_withdrawal_reserves_and_rejection_releases_funds(setup):
    from apps.marketplace.models import WithdrawalMethod

    seller = setup["sellers"][0]
    create_adjustment(
        seller=seller,
        amount=500,
        entry_type="adjustment",
        description="Earnings",
        idempotency_key="earnings-1",
        actor=setup["admin"],
    )
    method = WithdrawalMethod.objects.create(name="Bank transfer")
    seller_client = APIClient()
    seller_client.force_authenticate(seller)
    response = seller_client.post(
        "/api/v1/seller/marketplace/withdrawals/",
        {
            "method": str(method.id),
            "amount": "200",
            "account_details": "Bank account ending 1234",
            "idempotency_key": "withdraw-1",
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    withdrawal_id = response.json()["data"]["id"]
    remaining, _ = create_settlement(
        seller=seller,
        period_start=timezone.now() - timedelta(days=1),
        period_end=timezone.now(),
        idempotency_key="remaining",
        actor=setup["admin"],
    )
    assert remaining.amount == 300
    rejected = setup["admin_client"].post(
        f"/api/v1/admin/marketplace/withdrawals/{withdrawal_id}/review/",
        {"status": "rejected", "note": "Account correction required"},
        format="json",
    )
    assert rejected.status_code == 200, rejected.json()
    released, _ = create_settlement(
        seller=seller,
        period_start=timezone.now() - timedelta(days=1),
        period_end=timezone.now(),
        idempotency_key="released",
        actor=setup["admin"],
    )
    assert released.amount == 200
