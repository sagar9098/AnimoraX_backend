"""Bounded scheduled recovery; expired captures never re-open fulfilment."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.common.db_locks import row_lock_options
from apps.inventory.models import InventoryReservation
from apps.inventory.services.stock import release_order_reservation
from apps.orders.models import Order, OrderStatusHistory
from apps.payments.models import Payment, Refund

from .models import OrderExtraCharge, OrderReduction, OrderRefundPart
from .policies import business_settings


@transaction.atomic
def expire_change(row_id, *, force=False, actor=None, late_capture=False):
    initial = OrderReduction.objects.get(pk=row_id)
    Payment.objects.select_for_update().filter(order_id=initial.order_id).first()
    order = Order.objects.select_for_update().get(pk=initial.order_id)
    row = OrderReduction.objects.select_for_update().get(pk=row_id)
    charge = OrderExtraCharge.objects.select_for_update().filter(change=row).first()
    if row.status in ("completed", "rejected", "expired"):
        return False
    if row.status != "awaiting_payment" and not late_capture:
        return False
    if charge and charge.status == "captured" and not late_capture:
        return False
    deadline = row.payment_deadline or row.updated_at + timedelta(
        minutes=business_settings().extra_payment_timeout_minutes
    )
    if late_capture and (
        not charge or not charge.captured_at or charge.captured_at < deadline
    ):
        return False
    if not force and deadline > timezone.now():
        return False
    if force and deadline > timezone.now():
        raise ValidationError(
            "Wait until the configured extra-payment deadline before recovery."
        )
    for hold in InventoryReservation.objects.select_for_update().filter(
        pk__in=row.stock_holds, status="active"
    ):
        release_order_reservation(reservation=hold)
    row.status, row.stock_released_at = "expired", timezone.now()
    row.note = (
        "Extra-payment deadline expired; held additional stock "
        "released. Late captures are refunded without applying the "
        "edit."
    )
    row.save(update_fields=("status", "stock_released_at", "note", "updated_at"))
    if charge and charge.status != "captured":
        charge.status = "expired"
        charge.save(update_fields=("status", "updated_at"))
    if order.status == "revision_pending":
        order.status = row.before_snapshot.get("order", {}).get("status", "confirmed")
        order.save(update_fields=("status", "updated_at"))
        before = {
            str(part["id"]): part["status"]
            for part in row.before_snapshot.get("parts", [])
        }
        for part in order.seller_orders.select_for_update():
            if part.status == "revision_pending":
                part.status = before.get(str(part.pk), order.status)
                part.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=order, actor=actor, status=order.status, note=row.note
        )
    return True


@transaction.atomic
def expire_pending_order(order_id):
    payment = Payment.objects.select_for_update().filter(order_id=order_id).first()
    order = Order.objects.select_for_update().get(pk=order_id)
    if (
        order.status not in ("pending", "payment_pending", "payment_failed")
        or order.stock_expired_at
    ):
        return False
    if payment and payment.status in ("captured", "partially_refunded", "refunded"):
        return False
    if order.reductions.exclude(
        status__in=("completed", "rejected", "expired")
    ).exists():
        return False
    deadline = (payment.updated_at if payment else order.updated_at) + timedelta(
        minutes=business_settings().pending_order_timeout_minutes
    )
    reservations = InventoryReservation.objects.select_for_update().filter(
        order_item__seller_order__order=order, status="active"
    )
    if deadline > timezone.now():
        return False
    if order.seller_orders.exclude(
        status__in=("pending", "payment_pending", "payment_failed")
    ).exists():
        return False
    for reservation in reservations:
        release_order_reservation(reservation=reservation)
    order.stock_expired_at = timezone.now()
    order.status = "cancelled"
    order.save(update_fields=("stock_expired_at", "status", "updated_at"))
    order.seller_orders.update(status="cancelled", updated_at=timezone.now())
    if payment and payment.status not in ("captured", "partially_refunded", "refunded"):
        payment.status = "cancelled"
        payment.failure_code = "reservation_expired"
        payment.save(update_fields=("status", "failure_code", "updated_at"))
    from apps.billing.models import Invoice

    Invoice.objects.filter(order=order).update(status="cancelled")
    OrderStatusHistory.objects.create(
        order=order,
        status="cancelled",
        note="Unpaid checkout expired; reserved stock released by scheduled recovery.",
    )
    return True


def refund_expired_charge(charge_id):
    from apps.payments.services.processor import PaymentError

    from .gateway_order_changes import dispatch_refund_parts

    with transaction.atomic():
        initial = OrderExtraCharge.objects.select_related("change").get(pk=charge_id)
        payment = Payment.objects.select_for_update().get(
            order_id=initial.change.order_id
        )
        charge = (
            OrderExtraCharge.objects.select_for_update(**row_lock_options())
            .select_related("change")
            .get(pk=charge_id)
        )
        if (
            charge.status != "captured"
            or not charge.change.stock_released_at
            or charge.refunded_amount >= charge.amount
        ):
            return
        existing = Refund.objects.filter(recovery_extra_charge=charge).first()
        if existing:
            # An unconfirmed external refund is not submitted a second time.
            return
        pending = (
            OrderRefundPart.objects.filter(
                charge=charge, refund__status="pending"
            ).aggregate(total=Sum("amount"))["total"]
            or 0
        )
        remaining = charge.amount - charge.refunded_amount - pending
        if remaining <= 0:
            return
        refund = Refund.objects.create(
            payment=payment,
            recovery_extra_charge=charge,
            idempotency_key=f"expired-extra-{charge.pk}",
            amount=remaining,
            currency=charge.currency,
            supplemental_amount=remaining,
            reason="Extra payment captured after its reserved-stock deadline.",
        )
        OrderRefundPart.objects.create(
            refund=refund, charge=charge, provider=charge.provider, amount=remaining
        )
    try:
        dispatch_refund_parts(refund, payment)
    except PaymentError:
        # Existing admin refund history exposes the pending merchant review.
        pass


def refund_expired_primary(payment_id):
    from apps.payments.services.processor import (
        PaymentError,
        create_refund,
        settled_amount,
    )

    payment = Payment.objects.select_related("order").get(pk=payment_id)
    if not payment.order.stock_expired_at or payment.status not in (
        "captured",
        "partially_refunded",
    ):
        return
    if Refund.objects.filter(
        payment=payment, idempotency_key=f"expired-order-{payment.pk}"
    ).exists():
        return
    try:
        create_refund(
            payment_id=payment.pk,
            amount=settled_amount(payment),
            idempotency_key=f"expired-order-{payment.pk}",
            actor=None,
            reason=(
                "Payment captured after the unpaid order expired; stock was"
                " already released."
            ),
        )
    except PaymentError:
        pass


def finish_edit_after_refund(row_id):
    from .order_reductions import finalize_reduction

    row = OrderReduction.objects.filter(pk=row_id).first()
    if not row or row.status in ("completed", "rejected", "expired"):
        return
    try:
        finalize_reduction(row.pk, row.reviewed_by)
    except Exception:
        OrderReduction.objects.filter(pk=row.pk).exclude(
            status__in=("completed", "expired", "rejected")
        ).update(
            status="manual_review",
            note=(
                "Refund verified. Applying the approved edit needs review; "
                "do not refund again."
            ),
        )


def recover_orders(limit=100, *, scheduled=True):
    config = business_settings()
    if not config.extra_payment_recovery_enabled:
        return {"changes": 0, "orders": 0, "refunds": 0, "errors": 0}
    if scheduled:
        from .models import BusinessSettings

        with transaction.atomic():
            config = BusinessSettings.objects.select_for_update().get(pk=config.pk)
            now = timezone.now()
            if not config.extra_payment_recovery_enabled or (
                config.order_recovery_last_run_at
                and now
                < config.order_recovery_last_run_at
                + timedelta(seconds=config.order_recovery_interval_seconds)
            ):
                return {"changes": 0, "orders": 0, "refunds": 0, "errors": 0}
            config.order_recovery_last_run_at = now
            config.save(update_fields=("order_recovery_last_run_at",))
    result = {"changes": 0, "orders": 0, "refunds": 0, "errors": 0}
    now = timezone.now()
    cutoff = now - timedelta(minutes=config.extra_payment_timeout_minutes)
    ids = (
        OrderReduction.objects.filter(status="awaiting_payment")
        .filter(
            Q(payment_deadline__lte=now)
            | Q(payment_deadline__isnull=True, updated_at__lte=cutoff)
        )
        .order_by("updated_at")
        .values_list("pk", flat=True)[:limit]
    )
    for row_id in list(ids):
        try:
            result["changes"] += int(expire_change(row_id))
        except Exception:
            result["errors"] += 1
    cutoff = now - timedelta(minutes=config.pending_order_timeout_minutes)
    for order_id in list(
        Order.objects.filter(
            status__in=("pending", "payment_pending", "payment_failed"),
            updated_at__lte=cutoff,
        )
        .filter(Q(payment__isnull=True) | Q(payment__updated_at__lte=cutoff))
        .order_by("updated_at")
        .values_list("pk", flat=True)[:limit]
    ):
        try:
            result["orders"] += int(expire_pending_order(order_id))
        except Exception:
            result["errors"] += 1
    for charge_id in list(
        OrderExtraCharge.objects.filter(
            change__stock_released_at__isnull=False,
            status="captured",
            recovery_refund__isnull=True,
        )
        .order_by("created_at")
        .values_list("pk", flat=True)[:limit]
    ):
        try:
            refund_expired_charge(charge_id)
            result["refunds"] += 1
        except Exception:
            result["errors"] += 1
    for payment_id in list(
        Payment.objects.filter(
            order__stock_expired_at__isnull=False,
            status__in=("captured", "partially_refunded"),
        )
        .exclude(refunds__idempotency_key__startswith="expired-order-")
        .order_by("created_at")
        .values_list("pk", flat=True)[:limit]
    ):
        try:
            refund_expired_primary(payment_id)
        except Exception:
            result["errors"] += 1
    for row_id in list(
        OrderReduction.objects.filter(
            proposed__full_edit=True, refund__status="processed"
        )
        .exclude(status__in=("completed", "rejected", "expired"))
        .values_list("pk", flat=True)[:limit]
    ):
        finish_edit_after_refund(row_id)
    return result
