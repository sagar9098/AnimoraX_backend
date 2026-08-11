from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import CUSTOMER_ROLE
from apps.carts.models import Cart
from apps.checkout.models import Address, CheckoutQuote
from apps.inventory.models import InventoryReservation, InventoryTransaction
from apps.orders.models import (
    Order,
    OrderItem,
    OrderStatus,
    OrderStatusHistory,
    SellerOrder,
)
from apps.shipping.models import ShippingQuote

from .factories import build_order_setup

pytestmark = pytest.mark.django_db


@pytest.fixture
def order_setup():
    return build_order_setup()


def create_quote(setup, payment_method="cod"):
    response = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {
            "address": str(setup["address"].id),
            "payment_method": payment_method,
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    return response


def test_multi_seller_quote_and_idempotent_order_reserve_inventory(order_setup):
    quote_response = create_quote(order_setup)
    quote_data = quote_response.json()["data"]

    assert quote_data["subtotal"] == "250.00"
    assert quote_data["tax_total"] == "25.00"
    assert quote_data["shipping_total"] == "35.00"
    assert quote_data["grand_total"] == "310.00"
    assert len(quote_data["seller_quotes"]) == 2
    assert ShippingQuote.objects.count() == 2

    payload = {
        "checkout_quote": quote_data["id"],
        "idempotency_key": "checkout-order-1",
    }
    first = order_setup["client"].post(
        "/api/v1/orders/",
        payload,
        format="json",
    )
    repeated = order_setup["client"].post(
        "/api/v1/orders/",
        payload,
        format="json",
    )

    assert first.status_code == 201, first.json()
    assert repeated.status_code == 200
    assert first.json()["data"]["id"] == repeated.json()["data"]["id"]
    assert Order.objects.count() == 1
    assert SellerOrder.objects.count() == 2
    assert OrderItem.objects.count() == 2
    assert InventoryReservation.objects.count() == 2
    assert OrderStatusHistory.objects.count() == 6
    assert CheckoutQuote.objects.get().status == CheckoutQuote.Status.CONSUMED
    assert Cart.objects.get().status == Cart.Status.CONVERTED
    assert Order.objects.get().status == OrderStatus.CONFIRMED
    assert not SellerOrder.objects.exclude(status=OrderStatus.CONFIRMED).exists()
    assert not InventoryReservation.objects.exclude(
        status=InventoryReservation.Status.CONSUMED
    ).exists()
    for inventory, expected in zip(
        order_setup["inventories"],
        (Decimal("3.000"), Decimal("4.000")),
        strict=True,
    ):
        inventory.refresh_from_db()
        assert inventory.reserved_quantity == Decimal("0.000")
        assert inventory.on_hand_quantity == expected


def test_order_and_address_snapshots_survive_source_changes(order_setup):
    quote = create_quote(order_setup).json()["data"]
    response = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "snapshot-order",
        },
        format="json",
    )
    order_id = response.json()["data"]["id"]
    original_name = order_setup["variants"][0].product.name
    original_address = order_setup["address"].address_line_1

    product = order_setup["variants"][0].product
    product.name = "Renamed after order"
    product.save(update_fields=("name", "updated_at"))
    order_setup["address"].address_line_1 = "Changed after order"
    order_setup["address"].save(update_fields=("address_line_1", "updated_at"))

    detail = order_setup["client"].get(f"/api/v1/orders/{order_id}/")
    data = detail.json()["data"]
    assert data["address_snapshot"]["address_line_1"] == original_address
    names = {
        item["product_snapshot"]["name"]
        for seller_order in data["seller_orders"]
        for item in seller_order["items"]
    }
    assert original_name in names
    history = OrderStatusHistory.objects.first()
    with pytest.raises(TypeError, match="immutable"):
        history.save()


def test_price_change_after_quote_rejects_order_without_reservation(order_setup):
    quote = create_quote(order_setup).json()["data"]
    variant = order_setup["variants"][0]
    variant.selling_price = Decimal("80.00")
    variant.save(update_fields=("selling_price", "updated_at"))

    response = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "changed-price-order",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Order.objects.count() == 0
    assert InventoryReservation.objects.count() == 0
    assert CheckoutQuote.objects.get().status == CheckoutQuote.Status.ACTIVE


def test_stock_change_after_quote_rolls_back_entire_order(order_setup):
    quote = create_quote(order_setup).json()["data"]
    inventory = order_setup["inventories"][1]
    inventory.on_hand_quantity = Decimal("0.000")
    inventory.save(update_fields=("on_hand_quantity", "updated_at"))

    response = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "changed-stock-order",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Order.objects.count() == 0
    assert SellerOrder.objects.count() == 0
    assert OrderItem.objects.count() == 0
    assert InventoryReservation.objects.count() == 0
    order_setup["inventories"][0].refresh_from_db()
    assert order_setup["inventories"][0].reserved_quantity == Decimal("0.000")


def test_seller_sees_only_owned_suborder(order_setup):
    quote = create_quote(order_setup).json()["data"]
    order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "seller-visibility-order",
        },
        format="json",
    )
    seller_client = APIClient()
    seller_client.force_authenticate(order_setup["sellers"][0])

    response = seller_client.get("/api/v1/seller/orders/")

    assert response.status_code == 200
    assert response.json()["data"]["count"] == 1
    assert response.json()["data"]["results"][0]["seller"] == str(
        order_setup["sellers"][0].id
    )


def test_expired_quote_is_rejected(order_setup):
    quote_data = create_quote(order_setup).json()["data"]
    quote = CheckoutQuote.objects.get(pk=quote_data["id"])
    quote.expires_at = timezone.now()
    quote.save(update_fields=("expires_at",))

    response = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote_data["id"],
            "idempotency_key": "expired-quote-order",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Order.objects.count() == 0


def test_compensating_line_price_changes_invalidate_exact_quote_snapshot(order_setup):
    quote = create_quote(order_setup).json()["data"]
    first, second = order_setup["variants"]
    first.selling_price = Decimal("90.00")
    second.selling_price = Decimal("70.00")
    first.save(update_fields=("selling_price", "updated_at"))
    second.save(update_fields=("selling_price", "updated_at"))

    response = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "compensating-price-order",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Order.objects.count() == 0
    assert InventoryReservation.objects.count() == 0


def test_order_idempotency_key_cannot_be_reused_by_another_customer(order_setup):
    quote = create_quote(order_setup).json()["data"]
    created = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "customer-owned-key",
        },
        format="json",
    )
    assert created.status_code == 201
    other_customer = User.objects.create_user(
        email="other-order-customer@example.com",
        password="Strong-test-password-123",
    )
    other_customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    other_client = APIClient()
    other_client.force_authenticate(other_customer)

    response = other_client.post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "customer-owned-key",
        },
        format="json",
    )

    assert response.status_code == 403
    assert Order.objects.count() == 1


def test_expired_shipping_quote_is_rejected(order_setup):
    quote_data = create_quote(order_setup).json()["data"]
    ShippingQuote.objects.update(expires_at=timezone.now())

    response = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote_data["id"],
            "idempotency_key": "expired-shipping-order",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Order.objects.count() == 0


def test_quote_stock_failure_is_a_validation_response(order_setup):
    inventory = order_setup["inventories"][0]
    inventory.on_hand_quantity = Decimal("0.000")
    inventory.save(update_fields=("on_hand_quantity", "updated_at"))

    response = order_setup["client"].post(
        "/api/v1/checkout/quotes/",
        {
            "address": str(order_setup["address"].id),
            "payment_method": "cod",
        },
        format="json",
    )

    assert response.status_code == 400
    assert CheckoutQuote.objects.count() == 0


def test_checkout_rejects_another_customers_address(order_setup):
    other_customer = User.objects.create_user(
        email="address-owner@example.com",
        password="Strong-test-password-123",
    )
    other_address = Address.objects.create(
        user=other_customer,
        recipient_name="Other Customer",
        mobile_number="+919876543211",
        address_line_1="2 Private Road",
        city="Udaipur",
        state="Rajasthan",
        postal_code="313001",
        country_code="IN",
    )

    response = order_setup["client"].post(
        "/api/v1/checkout/quotes/",
        {
            "address": str(other_address.id),
            "payment_method": "cod",
        },
        format="json",
    )

    assert response.status_code == 403
    assert CheckoutQuote.objects.count() == 0


def test_address_api_assigns_and_switches_single_default(order_setup):
    Address.objects.filter(user=order_setup["customer"]).delete()
    first_payload = {
        "label": "First",
        "recipient_name": "Order Customer",
        "mobile_number": "+919876543210",
        "address_line_1": "1 First Road",
        "city": "Udaipur",
        "state": "Rajasthan",
        "postal_code": "313001",
        "country_code": "in",
    }
    first = order_setup["client"].post(
        "/api/v1/checkout/addresses/",
        first_payload,
        format="json",
    )
    second = order_setup["client"].post(
        "/api/v1/checkout/addresses/",
        {**first_payload, "label": "Second", "is_default": True},
        format="json",
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["data"]["is_default"] is True
    assert second.json()["data"]["is_default"] is True
    assert (
        Address.objects.filter(
            user=order_setup["customer"],
            is_default=True,
        ).count()
        == 1
    )
    assert Address.objects.get(pk=first.json()["data"]["id"]).is_default is False
    assert Address.objects.get(pk=second.json()["data"]["id"]).country_code == "IN"


def test_customer_can_cancel_unfulfilled_cod_order_and_restore_stock(order_setup):
    initial_stock = [
        Decimal(inventory.on_hand_quantity) for inventory in order_setup["inventories"]
    ]
    quote = create_quote(order_setup).json()["data"]
    created = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "cancel-cod-order",
        },
        format="json",
    )
    order_id = created.json()["data"]["id"]

    assert created.status_code == 201
    assert created.json()["data"]["can_cancel"] is True

    cancelled = order_setup["client"].post(
        f"/api/v1/orders/{order_id}/cancel/",
        {"reason": "Plans changed before fulfilment."},
        format="json",
    )
    repeated = order_setup["client"].post(
        f"/api/v1/orders/{order_id}/cancel/",
        {"reason": "Repeated request."},
        format="json",
    )

    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == OrderStatus.CANCELLED
    assert cancelled.json()["data"]["can_cancel"] is False
    assert repeated.status_code == 200
    assert not SellerOrder.objects.exclude(status=OrderStatus.CANCELLED).exists()
    assert OrderStatusHistory.objects.filter(status=OrderStatus.CANCELLED).count() == 3
    assert (
        InventoryTransaction.objects.filter(
            reference=cancelled.json()["data"]["order_number"],
            transaction_type=InventoryTransaction.Type.ADJUSTMENT,
        ).count()
        == 2
    )
    for inventory, expected in zip(
        order_setup["inventories"],
        initial_stock,
        strict=True,
    ):
        inventory.refresh_from_db()
        assert inventory.on_hand_quantity == expected
        assert inventory.reserved_quantity == Decimal("0.000")


def test_customer_cannot_cancel_after_seller_starts_fulfilment(order_setup):
    quote = create_quote(order_setup).json()["data"]
    created = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "packed-cancel-order",
        },
        format="json",
    )
    order_id = created.json()["data"]["id"]
    seller_order = SellerOrder.objects.filter(order_id=order_id).first()
    seller_order.status = OrderStatus.PACKED
    seller_order.save(update_fields=("status", "updated_at"))

    detail = order_setup["client"].get(f"/api/v1/orders/{order_id}/")
    response = order_setup["client"].post(
        f"/api/v1/orders/{order_id}/cancel/",
        {"reason": "Too late."},
        format="json",
    )

    assert detail.json()["data"]["can_cancel"] is False
    assert "fulfilment" in detail.json()["data"]["cancellation_blocker"]
    assert response.status_code == 400
    assert Order.objects.get(pk=order_id).status == OrderStatus.CONFIRMED
