from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.orders.models import Order
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


@pytest.fixture
def dashboard_setup():
    setup = build_order_setup()
    quote = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "cod"},
        format="json",
    )
    placed = setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote.json()["data"]["id"],
            "idempotency_key": "dashboard-order",
        },
        format="json",
    )
    assert placed.status_code == 201, placed.json()
    order = Order.objects.get(pk=placed.json()["data"]["id"])
    order.status = "confirmed"
    order.save(update_fields=("status",))
    admin = User.objects.create_user(
        email="dashboard-admin@example.test", password="Dashboard-test-password-123"
    )
    admin.groups.add(Group.objects.get(name="admin"))
    client = APIClient()
    client.force_authenticate(admin)
    return setup, order, client


def test_admin_analytics_counts_and_period_comparison_use_real_orders(dashboard_setup):
    _, order, client = dashboard_setup
    response = client.get("/api/v1/admin/dashboard/?days=7")
    assert response.status_code == 200, response.json()
    assert response["Cache-Control"] == "private, no-store"
    data = response.json()["data"]
    assert data["metrics"]["orders"]["total"] == 1
    assert data["metrics"]["customers"]["total"] == 1
    assert data["metrics"]["products"]["total"] == 2
    assert Decimal(data["metrics"]["sales"]["total"]) == order.grand_total
    assert sum(Decimal(day["current"]) for day in data["revenue"]) == order.grand_total
    assert sum(part["count"] for part in data["fulfilment"]) == 1
    Order.objects.filter(pk=order.pk).update(
        placed_at=timezone.now() - timedelta(days=8)
    )
    data = client.get("/api/v1/admin/dashboard/?days=7").json()["data"]
    assert data["metrics"]["orders"]["current"] == 0
    assert data["metrics"]["orders"]["previous"] == 1
    assert sum(part["count"] for part in data["fulfilment"]) == 1
    assert sum(Decimal(day["previous"]) for day in data["revenue"]) == order.grand_total
    assert (
        len(client.get("/api/v1/admin/dashboard/?days=30").json()["data"]["revenue"])
        == 30
    )
    assert client.get("/api/v1/admin/dashboard/?days=999").status_code == 400


def test_analytics_excludes_cancelled_sales_and_does_not_mix_currencies(
    dashboard_setup,
):
    _, order, client = dashboard_setup
    Order.objects.filter(pk=order.pk).update(status="cancelled")
    assert (
        Decimal(
            client.get("/api/v1/admin/dashboard/").json()["data"]["metrics"]["sales"][
                "total"
            ]
        )
        == 0
    )
    Order.objects.filter(pk=order.pk).update(status="confirmed", currency="USD")
    assert (
        Decimal(
            client.get("/api/v1/admin/dashboard/").json()["data"]["metrics"]["sales"][
                "total"
            ]
        )
        == 0
    )


def test_admin_orders_search_detail_and_permissions(dashboard_setup):
    setup, order, client = dashboard_setup
    listed = client.get("/api/v1/admin/orders/?page_size=1")
    assert listed.status_code == 200
    assert listed.json()["data"]["count"] == 1
    assert listed.json()["data"]["results"][0]["number"] == order.order_number
    assert (
        client.get("/api/v1/admin/orders/?search=missing-order").json()["data"]["count"]
        == 0
    )
    assert client.get(f"/api/v1/admin/orders/{order.pk}/").status_code == 200
    for endpoint in (
        "/api/v1/admin/dashboard/",
        "/api/v1/admin/orders/",
        f"/api/v1/admin/orders/{order.pk}/",
    ):
        assert setup["client"].get(endpoint).status_code == 403
        assert APIClient().get(endpoint).status_code == 401
