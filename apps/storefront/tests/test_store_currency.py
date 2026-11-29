import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.orders.models import Order
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


def test_currency_change_updates_cart_and_new_orders(
    django_capture_on_commit_callbacks,
):
    setup = build_order_setup()
    customer = setup["client"]
    admin = APIClient()
    admin.force_authenticate(
        User.objects.create_superuser(email="currency-admin@example.test")
    )
    branding = "/api/v1/admin/storefront/branding/"
    quotes = "/api/v1/checkout/quotes/"
    orders = "/api/v1/orders/"
    quote_payload = {"address": str(setup["address"].id), "payment_method": "cod"}
    assert admin.patch(branding, {"currency": "INR"}, format="json").status_code == 200
    original = customer.post(quotes, quote_payload, format="json")
    assert original.status_code == 201, original.data
    assert original.data["data"]["currency"] == "INR"
    assert (
        customer.patch(branding, {"currency": "USD"}, format="json").status_code == 403
    )
    changed = admin.patch(branding, {"currency": "USD"}, format="json")
    assert changed.status_code == 200, changed.data
    assert changed.data["data"]["currency"] == "USD"
    cart = customer.get("/api/v1/cart/")
    assert cart.data["data"]["currency"] == "USD"
    stale = customer.post(
        orders,
        {
            "checkout_quote": original.data["data"]["id"],
            "idempotency_key": "currency-stale",
        },
        format="json",
    )
    assert stale.status_code == 400, stale.data
    current = customer.post(quotes, quote_payload, format="json")
    assert current.status_code == 201, current.data
    assert current.data["data"]["currency"] == "USD"
    with django_capture_on_commit_callbacks(execute=True):
        placed = customer.post(
            orders,
            {
                "checkout_quote": current.data["data"]["id"],
                "idempotency_key": "currency-new",
            },
            format="json",
        )
    assert placed.status_code == 201, placed.data
    order = Order.objects.get(pk=placed.data["data"]["id"])
    assert order.currency == "USD"
    for invoice in order.invoices.all():
        assert invoice.currency == "USD"
        assert invoice.data["amount_in_words"].startswith("USD ")
    assert order.invoices.count() == 2
