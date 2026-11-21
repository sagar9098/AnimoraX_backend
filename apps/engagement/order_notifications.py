"""Send customers and sellers automatic updates as orders progress.

Messages use admin-editable NotificationTemplate rows (seeded by migration
0004). A missing or disabled template simply skips that message, and any
notification failure is logged instead of interrupting the order flow.
"""

import logging

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.orders.models import OrderStatus, OrderStatusHistory

from .services import EngagementConflict, dispatch_template

logger = logging.getLogger(__name__)

# Whole-order events (recorded once per order).
ORDER_EVENTS = {
    OrderStatus.CONFIRMED: "order-placed",
    OrderStatus.DELIVERED: "order-delivered",
    OrderStatus.CANCELLED: "order-cancelled",
}
# Per-package events (recorded per seller shipment).
PACKAGE_EVENTS = {
    OrderStatus.SHIPPED: "order-shipped",
    OrderStatus.OUT_FOR_DELIVERY: "order-out-for-delivery",
}
SELLER_NEW_ORDER = "seller-new-order"


def _display_name(user):
    return (user.first_name or "").strip() or "there"


def _orders_url(order):
    base = (getattr(settings, "PUBLIC_SITE_URL", "") or "").rstrip("/")
    return f"{base}/account/orders/{order.id}" if base else ""


def _send(*, user, template_code, context):
    try:
        dispatch_template(user=user, template_code=template_code, context=context)
    except EngagementConflict:
        # No active template for this event: the admin switched it off.
        return
    except Exception:  # noqa: BLE001 - notifications must never break orders
        logger.exception("Order notification %s failed", template_code)


def _order_context(order, **extra):
    return {
        "customer_name": _display_name(order.user),
        "order_number": order.order_number,
        "order_total": f"{order.grand_total:.2f}",
        "currency": order.currency,
        "order_url": _orders_url(order),
        **extra,
    }


def notify_status(history_id):
    history = (
        OrderStatusHistory.objects.select_related(
            "order__user", "seller_order__seller"
        )
        .filter(pk=history_id)
        .first()
    )
    if not history:
        return
    order = history.order
    if history.seller_order_id is None:
        code = ORDER_EVENTS.get(history.status)
        if code:
            _send(user=order.user, template_code=code, context=_order_context(order))
        return
    seller_order = history.seller_order
    code = PACKAGE_EVENTS.get(history.status)
    if code:
        _send(
            user=order.user,
            template_code=code,
            context=_order_context(
                order, package_number=seller_order.seller_order_number
            ),
        )
    if history.status == OrderStatus.CONFIRMED:
        _send(
            user=seller_order.seller,
            template_code=SELLER_NEW_ORDER,
            context={
                "seller_name": _display_name(seller_order.seller),
                "package_number": seller_order.seller_order_number,
                "package_total": f"{seller_order.grand_total:.2f}",
                "currency": order.currency,
            },
        )


@receiver(post_save, sender=OrderStatusHistory, dispatch_uid="order-status-notify")
def order_status_recorded(sender, instance, created, raw=False, **kwargs):
    if not created or raw:
        return
    # Only notify once the order change is committed, never for rolled-back work.
    transaction.on_commit(lambda: notify_status(instance.pk))
