from django.db import transaction

from apps.common.db_locks import row_lock_options
from apps.inventory.models import InventoryReservation
from apps.inventory.services.stock import adjust_inventory, release_order_reservation
from apps.payments.models import Payment, PaymentTransaction

from ..models import Order, OrderStatus, OrderStatusHistory


class OrderCancellationError(Exception):
    pass


ELIGIBLE_ORDER_STATUSES = {
    OrderStatus.PAYMENT_PENDING,
    OrderStatus.PAYMENT_FAILED,
    OrderStatus.CONFIRMED,
}
ELIGIBLE_SELLER_ORDER_STATUSES = {
    OrderStatus.PAYMENT_PENDING,
    OrderStatus.PAYMENT_FAILED,
    OrderStatus.CONFIRMED,
}


def _payment(order):
    try:
        return order.payment
    except Payment.DoesNotExist:
        return None


def cancellation_blocker(order, *, allow_refunded=False):
    payment = _payment(order)
    refunded = bool(
        allow_refunded
        and payment
        and payment.status == Payment.Status.REFUNDED
        and payment.refunded_amount == payment.amount
    )
    if order.status == OrderStatus.CANCELLED and not refunded:
        return "This order is already cancelled."
    eligible = ELIGIBLE_ORDER_STATUSES | (
        {OrderStatus.REFUNDED, OrderStatus.REVISION_PENDING, OrderStatus.CANCELLED}
        if refunded
        else set()
    )
    if order.status not in eligible:
        return "This order has progressed beyond the cancellation window."
    seller_orders = list(order.seller_orders.all())
    if any(
        seller_order.status
        not in (
            ELIGIBLE_SELLER_ORDER_STATUSES
            | (
                {
                    OrderStatus.REFUNDED,
                    OrderStatus.REVISION_PENDING,
                    OrderStatus.CANCELLED,
                }
                if refunded
                else set()
            )
        )
        for seller_order in seller_orders
    ):
        return "A seller has already started fulfilment."
    if any(seller_order.shipments.all() for seller_order in seller_orders):
        return "A shipment already exists for this order."
    if (
        payment
        and order.payment_method != "wallet"
        and payment.status not in {Payment.Status.FAILED, Payment.Status.CANCELLED}
        and not refunded
    ):
        return "An active or captured online payment requires assisted cancellation."
    return ""


@transaction.atomic
def cancel_customer_order(*, user, order_id, reason, allow_refunded=False):
    try:
        order = (
            Order.objects.select_for_update(**row_lock_options())
            .select_related("payment")
            .prefetch_related(
                "seller_orders__seller",
                "seller_orders__shipments",
                "seller_orders__items__inventory_reservation__inventory__warehouse",
                "seller_orders__items__inventory_reservation__inventory__variant__product",
            )
            .get(pk=order_id, user=user)
        )
    except Order.DoesNotExist as error:
        raise OrderCancellationError("Use an order owned by this customer.") from error
    if order.status == OrderStatus.CANCELLED:
        return order, False
    blocker = cancellation_blocker(order, allow_refunded=allow_refunded)
    if blocker:
        raise OrderCancellationError(blocker)

    for seller_order in order.seller_orders.all():
        for item in seller_order.items.all():
            reservation = item.inventory_reservation
            if not reservation:
                continue
            if reservation.status == InventoryReservation.Status.ACTIVE:
                release_order_reservation(reservation=reservation)
            elif reservation.status == InventoryReservation.Status.CONSUMED:
                adjust_inventory(
                    warehouse=reservation.inventory.warehouse,
                    variant=reservation.inventory.variant,
                    actor=seller_order.seller,
                    deltas={"on_hand_quantity": reservation.quantity},
                    reference=order.order_number,
                    note="Stock restored after customer cancellation.",
                    idempotency_key=f"order-cancel-{order.id}-{item.id}",
                )
        seller_order.status = OrderStatus.CANCELLED
        seller_order.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=order,
            seller_order=seller_order,
            status=OrderStatus.CANCELLED,
            actor=user,
            note=reason,
        )

    payment = _payment(order)
    if order.payment_method == "wallet":
        from apps.marketplace.wallets import cancel_wallet_payment

        cancel_wallet_payment(order)
    if payment and payment.status not in {
        Payment.Status.CANCELLED,
        Payment.Status.REFUNDED,
    }:
        payment.status = Payment.Status.CANCELLED
        payment.save(update_fields=("status", "updated_at"))
        PaymentTransaction.objects.get_or_create(
            idempotency_key=f"cancel-{payment.id}",
            defaults={
                "payment": payment,
                "transaction_type": PaymentTransaction.Type.CANCEL,
                "status": PaymentTransaction.Status.SUCCESS,
                "amount": payment.amount,
                "currency": payment.currency,
                "snapshot": {"reason": reason},
            },
        )

    order.status = OrderStatus.CANCELLED
    order.save(update_fields=("status", "updated_at"))
    OrderStatusHistory.objects.create(
        order=order,
        status=OrderStatus.CANCELLED,
        actor=user,
        note=reason,
    )
    return order, True
