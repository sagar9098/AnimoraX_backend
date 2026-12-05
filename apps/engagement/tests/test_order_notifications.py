from unittest.mock import patch

import pytest

from apps.engagement.models import Notification, NotificationTemplate
from apps.orders.models import Order, OrderStatus, OrderStatusHistory
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def order_notification_templates(db):
    # Transactional test flushes remove data-migration seeds in reused MySQL.
    from importlib import import_module

    from django.apps import apps

    import_module("apps.engagement.migrations.0004_order_notification_templates").seed(
        apps, None
    )


def place_order(setup, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        quote = setup["client"].post(
            "/api/v1/checkout/quotes/",
            {"address": str(setup["address"].id), "payment_method": "cod"},
            format="json",
        )
        response = setup["client"].post(
            "/api/v1/orders/",
            {
                "checkout_quote": quote.json()["data"]["id"],
                "idempotency_key": "notify-order",
            },
            format="json",
        )
    assert response.status_code == 201, response.json()
    return Order.objects.get(pk=response.json()["data"]["id"])


def in_app(user, code):
    return Notification.objects.filter(user=user, template__code=code, channel="in_app")


def record(order, status, django_capture_on_commit_callbacks, seller_order=None):
    with django_capture_on_commit_callbacks(execute=True):
        OrderStatusHistory.objects.create(
            order=order, seller_order=seller_order, status=status
        )


def test_placing_an_order_notifies_customer_and_each_seller(
    django_capture_on_commit_callbacks,
):
    setup = build_order_setup()
    order = place_order(setup, django_capture_on_commit_callbacks)

    placed = in_app(setup["customer"], "order-placed")
    assert placed.count() == 1
    assert order.order_number in placed.get().subject
    assert placed.get().status == Notification.Status.SENT
    # Email is queued for the delivery worker.
    assert Notification.objects.filter(
        user=setup["customer"], template__code="order-placed", channel="email"
    ).exists()
    for seller in setup["sellers"]:
        seller_note = in_app(seller, "seller-new-order").get()
        assert seller_note.body.startswith(f"Hi {seller.first_name or 'there'}")


def test_shipping_updates_are_per_package_and_never_duplicated(
    django_capture_on_commit_callbacks,
):
    setup = build_order_setup()
    order = place_order(setup, django_capture_on_commit_callbacks)
    first, second = order.seller_orders.order_by("created_at")

    record(order, OrderStatus.SHIPPED, django_capture_on_commit_callbacks, first)
    # A mirrored whole-order "shipped" entry must not send a second message.
    record(order, OrderStatus.SHIPPED, django_capture_on_commit_callbacks)
    record(order, OrderStatus.SHIPPED, django_capture_on_commit_callbacks, second)

    shipped = in_app(setup["customer"], "order-shipped")
    assert shipped.count() == 2
    assert {n.context["package_number"] for n in shipped} == {
        first.seller_order_number,
        second.seller_order_number,
    }


def test_delivery_and_cancellation_notify_once_for_the_whole_order(
    django_capture_on_commit_callbacks,
):
    setup = build_order_setup()
    order = place_order(setup, django_capture_on_commit_callbacks)
    seller_order = order.seller_orders.first()

    capture = django_capture_on_commit_callbacks
    record(order, OrderStatus.DELIVERED, capture, seller_order)
    assert not in_app(setup["customer"], "order-delivered").exists()
    record(order, OrderStatus.DELIVERED, django_capture_on_commit_callbacks)
    record(order, OrderStatus.CANCELLED, django_capture_on_commit_callbacks)

    assert in_app(setup["customer"], "order-delivered").count() == 1
    assert in_app(setup["customer"], "order-cancelled").count() == 1


def test_disabled_template_is_skipped_quietly(django_capture_on_commit_callbacks):
    NotificationTemplate.objects.filter(code="order-placed").update(is_active=False)
    setup = build_order_setup()
    place_order(setup, django_capture_on_commit_callbacks)
    assert not in_app(setup["customer"], "order-placed").exists()


def test_notification_failure_never_breaks_checkout(django_capture_on_commit_callbacks):
    setup = build_order_setup()
    with patch(
        "apps.engagement.order_notifications.dispatch_template",
        side_effect=RuntimeError("smtp down"),
    ):
        order = place_order(setup, django_capture_on_commit_callbacks)
    assert order.status == OrderStatus.CONFIRMED
