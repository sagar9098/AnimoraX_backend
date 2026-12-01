from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.carts.models import CartItem
from apps.carts.services.cart import create_guest_cart
from apps.marketplace.models import GuestCheckoutSession
from apps.orders.models import Order
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


def test_guest_checkout_private_session_billing_and_retry():
    data = build_order_setup()
    cart, token = create_guest_cart()
    CartItem.objects.create(cart=cart, variant=data["variants"][0], quantity=1)
    client = APIClient()
    client.credentials(HTTP_X_CART_TOKEN=token)
    shipping = data["address"].snapshot()
    shipping.pop("latitude")
    shipping.pop("longitude")
    billing = {**shipping, "address_line_1": "Separate billing street"}
    result = client.post(
        "/api/v1/marketplace/guest/quotes/",
        {
            "email": "guest@example.com",
            "address": shipping,
            "billing_address": billing,
            "payment_method": "cod",
        },
        format="json",
    )
    assert result.status_code == 201, result.data
    quote = result.data["data"]
    access = quote["guest_checkout_token"]
    client.credentials(HTTP_X_CART_TOKEN=access)
    payload = {"checkout_quote": quote["id"], "idempotency_key": "guest-order-test"}
    result = client.post("/api/v1/marketplace/guest/orders/", payload, format="json")
    assert result.status_code == 201, result.data
    order_id = result.data["data"]["id"]
    assert (
        client.post(
            "/api/v1/marketplace/guest/orders/", payload, format="json"
        ).status_code
        == 200
    )
    order = Order.objects.get(pk=order_id)
    assert order.guest_email == "guest@example.com"
    assert not order.user.is_active
    assert not order.user.has_usable_password()
    assert order.billing_address_snapshot["address_line_1"] == "Separate billing street"
    assert (
        client.get(f"/api/v1/marketplace/guest/orders/{order_id}/").status_code == 200
    )
    outsider = APIClient()
    _, other_token = create_guest_cart()
    outsider.credentials(HTTP_X_CART_TOKEN=other_token)
    assert (
        outsider.get(f"/api/v1/marketplace/guest/orders/{order_id}/").status_code == 404
    )
    session = GuestCheckoutSession.objects.get(user=order.user)
    session.expires_at = timezone.now() - timedelta(seconds=1)
    session.save()
    assert (
        client.get(f"/api/v1/marketplace/guest/orders/{order_id}/").status_code == 404
    )


def test_guest_cannot_access_customer_order_or_use_forged_session():
    client = APIClient()
    client.credentials(HTTP_X_CART_TOKEN="forged:invalid:signature" + "x" * 32)
    assert (
        client.get(
            "/api/v1/marketplace/guest/orders/00000000-0000-0000-0000-000000000000/"
        ).status_code
        == 403
    )
