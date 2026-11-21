"""Issue invoices when orders are confirmed; cancel them with the order."""

import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.orders.models import OrderStatus, OrderStatusHistory

from . import services

logger = logging.getLogger(__name__)


def _issue_and_email(history_id):
    history = (
        OrderStatusHistory.objects.select_related("order__user")
        .filter(pk=history_id)
        .first()
    )
    if not history:
        return
    try:
        invoices = services.issue_order_invoices(history.order)
    except Exception:  # noqa: BLE001 - billing must never break order flow
        logger.exception("Invoice issue failed for %s", history.order.order_number)
        return
    # Email failures are recorded on the invoice and retried by the worker.
    services.email_invoices([invoice for invoice in invoices if not invoice.emailed_at])


@receiver(post_save, sender=OrderStatusHistory, dispatch_uid="billing-invoice-events")
def order_status_recorded(sender, instance, created, raw=False, **kwargs):
    if not created or raw:
        return
    if instance.status == OrderStatus.CONFIRMED and instance.seller_order_id is None:
        transaction.on_commit(lambda: _issue_and_email(instance.pk))
    elif instance.status == OrderStatus.CANCELLED:
        if instance.seller_order_id:
            services.cancel_invoice_for(instance.seller_order)
        else:
            for seller_order in instance.order.seller_orders.all():
                services.cancel_invoice_for(seller_order)
