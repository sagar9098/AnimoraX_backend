from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.common.db_locks import row_lock_options
from apps.inventory.models import InventoryReservation
from apps.inventory.services.stock import (
    InventoryError,
    consume_reservation,
    release_order_reservation,
    reserve_inventory_for_checkout,
)
from apps.orders.models import (
    Order,
    OrderStatus,
    OrderStatusHistory,
    SellerOrder,
)

from ..models import Payment, PaymentProvider, PaymentTransaction, Refund
from ..providers.base import (
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from ..providers.registry import registry


class PaymentError(Exception):
    pass


class PaymentConflict(PaymentError):
    pass


class PaymentOwnershipError(PaymentError):
    pass


class PaymentGatewayUnavailable(PaymentError):
    pass


def _transaction_once(payment, transaction_type, idempotency_key, **values):
    return PaymentTransaction.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={
            "payment": payment,
            "transaction_type": transaction_type,
            **values,
        },
    )[0]


def _set_order_status(order, status, note, actor=None):
    if order.status != status:
        order.status = status
        order.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=order,
            status=status,
            actor=actor,
            note=note,
        )
    for seller_order in SellerOrder.objects.select_for_update().filter(order=order):
        if seller_order.status == status:
            continue
        seller_order.status = status
        seller_order.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=order,
            seller_order=seller_order,
            status=status,
            actor=actor,
            note=note,
        )


def _order_items(order):
    return list(
        order.seller_orders.select_related("seller").prefetch_related(
            "items__inventory_reservation__inventory__warehouse",
            "items__inventory_reservation__inventory__variant",
        )
    )


def _release_active_reservations(order):
    for seller_order in _order_items(order):
        for item in seller_order.items.all():
            reservation = item.inventory_reservation
            if reservation and reservation.status == InventoryReservation.Status.ACTIVE:
                release_order_reservation(reservation=reservation)


def _consume_active_reservations(order):
    for seller_order in _order_items(order):
        for item in seller_order.items.all():
            reservation = item.inventory_reservation
            if not reservation:
                raise PaymentConflict("An order item has no inventory reservation.")
            if reservation.status == InventoryReservation.Status.CONSUMED:
                continue
            if reservation.status != InventoryReservation.Status.ACTIVE:
                raise PaymentConflict(
                    "Inventory is no longer reserved for this payment."
                )
            consume_reservation(
                reservation=reservation,
                actor=seller_order.seller,
            )


def _provider_supports_order(provider, order):
    countries = {
        str(value).upper()
        for value in provider.configuration.get("supported_countries", ())
    }
    currencies = {
        str(value).upper()
        for value in provider.configuration.get("supported_currencies", ())
    }
    if provider.adapter_code == PaymentProvider.Adapter.PHONEPE:
        countries = countries or {"IN"}
        currencies = currencies or {"INR"}
    country = str(order.address_snapshot.get("country_code", "")).upper()
    return (not countries or country in countries) and (
        not currencies or order.currency.upper() in currencies
    )


def _payment_provider(order, provider_code=None):
    providers = PaymentProvider.objects.filter(is_active=True)
    if provider_code:
        provider = providers.filter(code=provider_code).first()
    else:
        provider = providers.filter(is_default=True).first()
    if not provider:
        raise PaymentGatewayUnavailable("The selected payment provider is unavailable.")
    if not _provider_supports_order(provider, order):
        raise PaymentConflict(
            "The selected payment provider does not support this country or currency."
        )
    return provider


def _adapter(provider):
    try:
        return registry.get(provider.adapter_code)
    except LookupError as error:
        raise PaymentGatewayUnavailable("Payment provider is unavailable.") from error


def _mark_failed(payment_id, error_code, source_key):
    with transaction.atomic():
        payment = (
            Payment.objects.select_for_update(**row_lock_options())
            .select_related("order")
            .get(pk=payment_id)
        )
        if payment.status in {
            Payment.Status.CAPTURED,
            Payment.Status.PARTIALLY_REFUNDED,
            Payment.Status.REFUNDED,
        }:
            return payment
        if payment.order.stock_expired_at:
            raise PaymentConflict("This checkout expired. Place a new order instead.")
        if payment.status != Payment.Status.FAILED:
            payment.status = Payment.Status.FAILED
            payment.failure_code = error_code
            payment.failed_at = timezone.now()
            payment.save(
                update_fields=(
                    "status",
                    "failure_code",
                    "failed_at",
                    "updated_at",
                )
            )
            _release_active_reservations(payment.order)
            _set_order_status(
                payment.order,
                OrderStatus.PAYMENT_FAILED,
                "Payment failed; active inventory reservations were released.",
            )
        _transaction_once(
            payment,
            PaymentTransaction.Type.FAILURE,
            f"failure-{payment.id}-{source_key}",
            status=PaymentTransaction.Status.FAILED,
            error_code=error_code,
        )
        return payment


def _initialize_provider_order(payment_id, transaction_type, source_key):
    payment = Payment.objects.select_related("provider", "order").get(pk=payment_id)
    try:
        result = _adapter(payment.provider).create_order(payment.provider, payment)
        if (
            result.amount != payment.amount
            or result.currency.upper() != payment.currency.upper()
            or not result.provider_order_id
        ):
            raise PaymentProviderError("provider_amount_mismatch")
    except PaymentProviderError as error:
        _mark_failed(payment.id, error.code, source_key)
        raise PaymentGatewayUnavailable(
            "The payment provider could not initialize payment."
        ) from error
    except Exception as error:
        _mark_failed(payment.id, "provider_unavailable", source_key)
        raise PaymentGatewayUnavailable(
            "The payment provider could not initialize payment."
        ) from error

    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.id)
        if locked.status == Payment.Status.CREATED and locked.provider_order_id:
            return locked, False
        if locked.status != Payment.Status.INITIALIZING:
            raise PaymentConflict("Payment is no longer awaiting initialization.")
        locked.provider_order_id = result.provider_order_id
        locked.checkout_url = result.checkout_url
        locked.status = Payment.Status.CREATED
        locked.failure_code = ""
        locked.failed_at = None
        locked.save(
            update_fields=(
                "provider_order_id",
                "checkout_url",
                "status",
                "failure_code",
                "failed_at",
                "updated_at",
            )
        )
        _transaction_once(
            locked,
            transaction_type,
            f"{transaction_type}-{locked.id}-{source_key}",
            status=PaymentTransaction.Status.SUCCESS,
            provider_reference=result.provider_order_id,
            amount=result.amount,
            currency=result.currency,
            snapshot={"provider_status": result.status},
        )
        return locked, True


def create_payment(*, user, order_id, idempotency_key, provider_code=None):
    existing = Payment.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.order.user_id != user.id:
            raise PaymentOwnershipError(
                "The idempotency key belongs to another customer."
            )
        if existing.order_id != order_id:
            raise PaymentConflict("The idempotency key was used for another order.")
        return existing, False
    try:
        with transaction.atomic():
            try:
                order = Order.objects.select_for_update().get(pk=order_id, user=user)
            except Order.DoesNotExist as error:
                raise PaymentOwnershipError(
                    "Use an order owned by this customer."
                ) from error
            if order.payment_method != "online":
                raise PaymentConflict("Online payment is not enabled for this order.")
            if order.status != OrderStatus.PAYMENT_PENDING:
                raise PaymentConflict("The order is not awaiting payment.")
            existing_for_order = Payment.objects.filter(order=order).first()
            if existing_for_order:
                return existing_for_order, False
            payment = Payment.objects.create(
                order=order,
                provider=_payment_provider(order, provider_code),
                idempotency_key=idempotency_key,
                amount=order.grand_total,
                currency=order.currency,
            )
    except IntegrityError:
        existing = Payment.objects.filter(order_id=order_id).first()
        if existing and existing.order.user_id == user.id:
            return existing, False
        raise
    return _initialize_provider_order(
        payment.id,
        PaymentTransaction.Type.CREATE,
        idempotency_key,
    )


def _capture_verified(payment_id, result, source_key):
    with transaction.atomic():
        payment = (
            Payment.objects.select_for_update(**row_lock_options())
            .select_related("order")
            .get(pk=payment_id)
        )
        if payment.status in {
            Payment.Status.CAPTURED,
            Payment.Status.PARTIALLY_REFUNDED,
            Payment.Status.REFUNDED,
        }:
            return payment, False
        expired_order = bool(
            Order.objects.select_for_update().get(pk=payment.order_id).stock_expired_at
        )
        if not expired_order and payment.status not in {
            Payment.Status.CREATED,
            Payment.Status.AUTHORIZED,
        }:
            raise PaymentConflict("Payment is not awaiting verification.")
        if (
            result.status != "captured"
            or result.provider_order_id != payment.provider_order_id
            or result.amount != payment.amount
            or result.currency.upper() != payment.currency.upper()
        ):
            raise PaymentConflict("Provider payment details do not match the order.")
        if not expired_order:
            _consume_active_reservations(payment.order)
        payment.status = Payment.Status.CAPTURED
        payment.provider_payment_id = result.provider_payment_id
        payment.failure_code = ""
        payment.paid_at = timezone.now()
        payment.save(
            update_fields=(
                "status",
                "provider_payment_id",
                "failure_code",
                "paid_at",
                "updated_at",
            )
        )
        if expired_order:
            from apps.marketplace.order_recovery import refund_expired_primary

            transaction.on_commit(
                lambda: refund_expired_primary(payment.pk), robust=True
            )
        else:
            _set_order_status(
                payment.order,
                OrderStatus.CONFIRMED,
                "Payment verified server-side and inventory reservations consumed.",
            )
        _transaction_once(
            payment,
            PaymentTransaction.Type.VERIFY,
            f"verify-{payment.id}-{source_key}",
            status=PaymentTransaction.Status.SUCCESS,
            provider_reference=result.provider_payment_id,
            amount=result.amount,
            currency=result.currency,
            snapshot={"provider_status": result.status},
        )
        return payment, True


def verify_payment(*, user, payment_id, provider_payment_id, signature):
    try:
        payment = Payment.objects.select_related("provider", "order").get(
            pk=payment_id,
            order__user=user,
        )
    except Payment.DoesNotExist as error:
        raise PaymentOwnershipError("Use a payment owned by this customer.") from error
    if payment.status in {
        Payment.Status.CAPTURED,
        Payment.Status.PARTIALLY_REFUNDED,
        Payment.Status.REFUNDED,
    }:
        return payment, False
    try:
        result = _adapter(payment.provider).verify_payment(
            payment.provider,
            payment,
            provider_payment_id,
            signature,
        )
    except PaymentProviderError as error:
        if error.code == "invalid_signature":
            raise PaymentConflict("Payment signature verification failed.") from error
        raise PaymentGatewayUnavailable(
            "The payment provider could not verify payment."
        ) from error
    except Exception as error:
        raise PaymentGatewayUnavailable(
            "The payment provider could not verify payment."
        ) from error
    return _capture_verified(payment.id, result, provider_payment_id)


def fail_payment(*, payment_id, error_code, source_key):
    return _mark_failed(payment_id, error_code, source_key)


def retry_payment(*, user, payment_id, idempotency_key):
    with transaction.atomic():
        try:
            payment = (
                Payment.objects.select_for_update(**row_lock_options())
                .select_related("order")
                .get(pk=payment_id, order__user=user)
            )
        except Payment.DoesNotExist as error:
            raise PaymentOwnershipError(
                "Use a payment owned by this customer."
            ) from error
        retry_key = f"retry-{payment.id}-{idempotency_key}"
        if PaymentTransaction.objects.filter(idempotency_key=retry_key).exists():
            return payment, False
        if payment.status != Payment.Status.FAILED:
            raise PaymentConflict("Only a failed payment can be retried.")
        expiry = timezone.now() + timedelta(
            minutes=getattr(settings, "ORDER_RESERVATION_EXPIRY_MINUTES", 30)
        )
        for seller_order in _order_items(payment.order):
            for item in seller_order.items.all():
                previous = item.inventory_reservation
                if previous and previous.status == InventoryReservation.Status.ACTIVE:
                    continue
                if not previous:
                    raise PaymentConflict("Order item inventory reference is missing.")
                try:
                    reservation = reserve_inventory_for_checkout(
                        inventory=previous.inventory,
                        quantity=item.quantity,
                        customer=user,
                        idempotency_key=(
                            f"payment-retry-{payment.id}-"
                            f"{payment.attempt_count + 1}-{item.id}"
                        ),
                        reference_id=str(item.id),
                        expires_at=expiry,
                    )
                except InventoryError as error:
                    raise PaymentConflict(
                        "Stock is unavailable for payment retry."
                    ) from error
                item.inventory_reservation = reservation
                item.save(update_fields=("inventory_reservation",))
        payment.status = Payment.Status.INITIALIZING
        payment.attempt_count += 1
        payment.provider_order_id = ""
        payment.provider_payment_id = ""
        payment.checkout_url = ""
        payment.failure_code = ""
        payment.failed_at = None
        payment.save(
            update_fields=(
                "status",
                "attempt_count",
                "provider_order_id",
                "provider_payment_id",
                "checkout_url",
                "failure_code",
                "failed_at",
                "updated_at",
            )
        )
        _set_order_status(
            payment.order,
            OrderStatus.PAYMENT_PENDING,
            "Payment retry started and inventory was reserved again.",
            actor=user,
        )
        _transaction_once(
            payment,
            PaymentTransaction.Type.RETRY,
            retry_key,
            status=PaymentTransaction.Status.PENDING,
        )
    initialized, _ = _initialize_provider_order(
        payment.id,
        PaymentTransaction.Type.CREATE,
        f"retry-{idempotency_key}",
    )
    return initialized, True


def extra_captured(payment):
    from apps.marketplace.models import OrderExtraCharge, OrderReduction

    wallet = -(
        OrderReduction.objects.filter(
            order=payment.order, wallet_entry__isnull=False
        ).aggregate(total=Sum("wallet_entry__amount"))["total"]
        or Decimal(0)
    )
    gateway = OrderExtraCharge.objects.filter(
        change__order=payment.order, status="captured"
    ).aggregate(total=Sum("amount"))["total"] or Decimal(0)
    return wallet + gateway


def wallet_extra_captured(payment):
    from apps.marketplace.models import OrderReduction

    return -(
        OrderReduction.objects.filter(
            order=payment.order, wallet_entry__isnull=False
        ).aggregate(total=Sum("wallet_entry__amount"))["total"]
        or Decimal(0)
    )


def settled_amount(payment):
    wallet_refunds = Refund.objects.filter(
        payment=payment, status="processed"
    ).aggregate(total=Sum(F("wallet_amount") + F("supplemental_amount")))[
        "total"
    ] or Decimal("0")
    return (
        payment.amount
        - payment.refunded_amount
        + extra_captured(payment)
        - wallet_refunds
    )


class ProviderRefund:
    def __init__(self, refund):
        self.refund = refund
        self.amount = refund.amount - refund.wallet_amount - refund.supplemental_amount

    def __getattr__(self, name):
        return getattr(self.refund, name)


def _match_refund_request(refund, payment_id, amount, reason, manual_reference):
    if (
        str(refund.payment_id) != str(payment_id)
        or refund.amount != Decimal(str(amount)).quantize(Decimal("0.01"))
        or refund.reason != reason
        or refund.manual_reference != manual_reference
    ):
        raise PaymentConflict("This refund key was already used for another request.")
    return refund, False


def create_refund(
    *, payment_id, amount, reason, idempotency_key, actor, manual_reference=""
):
    existing = Refund.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        return _match_refund_request(
            existing, payment_id, amount, reason, manual_reference
        )
    with transaction.atomic():
        payment = (
            Payment.objects.select_for_update(**row_lock_options())
            .select_related("provider", "order")
            .get(pk=payment_id)
        )
        from apps.marketplace.models import OrderReduction

        active_reduction = (
            OrderReduction.objects.filter(order=payment.order)
            .exclude(status__in=("completed", "rejected", "expired"))
            .first()
        )
        if (
            active_reduction
            and idempotency_key != f"order-reduction-{active_reduction.pk}"
        ):
            raise PaymentConflict(
                "Resolve the pending quantity-reduction refund first."
            )
        if active_reduction and (
            active_reduction.status
            not in {"refunding", "refund_pending", "manual_review"}
            or active_reduction.refund_amount != Decimal(amount)
        ):
            raise PaymentConflict(
                "Approve the exact quantity-change refund through its review action."
            )
        existing = Refund.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return _match_refund_request(
                existing, payment_id, amount, reason, manual_reference
            )
        if payment.status not in {
            Payment.Status.CAPTURED,
            Payment.Status.PARTIALLY_REFUNDED,
        }:
            raise PaymentConflict("Only a captured payment can be refunded.")
        amount = Decimal(amount).quantize(Decimal("0.01"))
        committed = Refund.objects.filter(
            payment=payment, status__in=(Refund.Status.PENDING, Refund.Status.PROCESSED)
        )
        parts = committed.aggregate(
            provider=Sum(F("amount") - F("wallet_amount") - F("supplemental_amount")),
            wallet=Sum("wallet_amount"),
        )
        provider_available = payment.amount - (parts["provider"] or Decimal("0"))
        wallet_available = max(
            Decimal("0"),
            wallet_extra_captured(payment) - (parts["wallet"] or Decimal("0")),
        )
        from apps.marketplace.models import OrderExtraCharge, OrderRefundPart

        gateway_available = sum(
            (
                charge.amount
                - (
                    OrderRefundPart.objects.filter(
                        charge=charge, refund__status__in=("pending", "processed")
                    ).aggregate(total=Sum("amount"))["total"]
                    or Decimal(0)
                )
                for charge in OrderExtraCharge.objects.filter(
                    change__order=payment.order, status="captured"
                )
            ),
            Decimal(0),
        )
        available = provider_available + wallet_available + gateway_available
        wallet_amount = min(amount, wallet_available)
        if amount <= 0 or amount > available:
            raise PaymentConflict("Refund amount exceeds the refundable balance.")
        if (
            payment.provider.adapter_code == "internal_cash"
            and amount - wallet_amount > gateway_available
            and not manual_reference
        ):
            raise PaymentConflict(
                "Record the completed cash or bank refund transfer reference first."
            )
        refund = Refund.objects.create(
            manual_reference=manual_reference,
            wallet_amount=wallet_amount,
            destination="wallet"
            if payment.provider.adapter_code == "wallet" or wallet_amount == amount
            else "split"
            if wallet_amount
            else "original",
            payment=payment,
            idempotency_key=idempotency_key,
            amount=amount,
            currency=payment.currency,
            reason=reason,
        )
        if gateway_available:
            from apps.marketplace.gateway_order_changes import reserve_refund_parts

            reserve_refund_parts(refund, payment, amount - wallet_amount)
    if refund.gateway_parts.exists():
        from apps.marketplace.gateway_order_changes import dispatch_refund_parts

        return dispatch_refund_parts(refund, payment)
    provider_refund = ProviderRefund(refund)
    try:
        result = (
            _adapter(payment.provider).create_refund(
                payment.provider, payment, provider_refund
            )
            if provider_refund.amount
            else RefundResult(
                f"wallet-share-{refund.pk}", Decimal("0"), refund.currency, "processed"
            )
        )
    except PaymentProviderError as error:
        refund.status = Refund.Status.PENDING
        refund.failure_code = error.code
        refund.save(update_fields=("status", "failure_code", "updated_at"))
        _transaction_once(
            payment,
            PaymentTransaction.Type.REFUND,
            f"refund-failed-{refund.id}",
            status=PaymentTransaction.Status.PENDING,
            amount=refund.amount,
            currency=refund.currency,
            snapshot={
                "destination": refund.destination,
                "wallet_amount": str(refund.wallet_amount),
                "provider_amount": str(refund.amount - refund.wallet_amount),
            },
            error_code=error.code,
        )
        raise PaymentGatewayUnavailable(
            "The refund outcome is unconfirmed. Review the provider before retrying."
        ) from error
    except Exception as error:
        refund.status = Refund.Status.PENDING
        refund.failure_code = "provider_unavailable"
        refund.save(update_fields=("status", "failure_code", "updated_at"))
        _transaction_once(
            payment,
            PaymentTransaction.Type.REFUND,
            f"refund-failed-{refund.id}",
            status=PaymentTransaction.Status.PENDING,
            amount=refund.amount,
            currency=refund.currency,
            snapshot={
                "destination": refund.destination,
                "wallet_amount": str(refund.wallet_amount),
                "provider_amount": str(refund.amount - refund.wallet_amount),
            },
            error_code="provider_unavailable",
        )
        raise PaymentGatewayUnavailable(
            "The refund outcome is unconfirmed. Review the provider before retrying."
        ) from error
    if (
        result.amount != provider_refund.amount
        or result.currency.upper() != refund.currency.upper()
    ):
        refund.status = Refund.Status.PENDING
        refund.failure_code = "invalid_provider_response"
        refund.save(update_fields=("status", "failure_code", "updated_at"))
        raise PaymentGatewayUnavailable("The provider returned an invalid refund.")
    refund.provider_refund_id = result.provider_refund_id
    refund.save(update_fields=("provider_refund_id", "updated_at"))
    if result.status == "processed":
        return complete_refund(
            refund_id=refund.id,
            source_key=result.provider_refund_id,
            actor=actor,
        )[0], True
    _transaction_once(
        payment,
        PaymentTransaction.Type.REFUND,
        f"refund-pending-{refund.id}",
        status=PaymentTransaction.Status.PENDING,
        provider_reference=result.provider_refund_id,
        amount=refund.amount,
        currency=refund.currency,
    )
    return refund, True


def complete_refund(*, refund_id, source_key, actor=None):
    with transaction.atomic():
        refund = (
            Refund.objects.select_for_update(**row_lock_options())
            .select_related("payment__order")
            .get(pk=refund_id)
        )
        if refund.status == Refund.Status.PROCESSED:
            return refund, False
        if refund.status == Refund.Status.FAILED:
            raise PaymentConflict("A failed refund cannot be completed.")
        payment = Payment.objects.select_for_update().get(pk=refund.payment_id)
        if refund.gateway_parts.exclude(status="processed").exists():
            raise PaymentConflict(
                "Wait for every gateway refund component to be verified."
            )
        from apps.marketplace.models import OrderExtraCharge

        for part in refund.gateway_parts.filter(charge__isnull=False):
            charge = OrderExtraCharge.objects.select_for_update().get(pk=part.charge_id)
            charge.refunded_amount += part.amount
            if charge.refunded_amount > charge.amount:
                raise PaymentConflict(
                    "Supplemental refund exceeds its captured amount."
                )
            charge.save(update_fields=("refunded_amount", "updated_at"))
        payment.refunded_amount += (
            refund.amount - refund.wallet_amount - refund.supplemental_amount
        )
        if refund.wallet_amount:
            from apps.marketplace.wallets import wallet_change

            wallet_change(
                user=payment.order.user,
                currency=refund.currency,
                amount=refund.wallet_amount,
                kind="refund",
                reference=f"refund-wallet-share-{refund.pk}",
                reason=refund.reason or "Order refund",
                order=payment.order,
            )
        wallet_refunds = (
            (
                Refund.objects.filter(payment=payment, status="processed").aggregate(
                    total=Sum(F("wallet_amount") + F("supplemental_amount"))
                )["total"]
                or Decimal("0")
            )
            + refund.wallet_amount
            + refund.supplemental_amount
        )
        if (
            payment.amount
            - payment.refunded_amount
            + extra_captured(payment)
            - wallet_refunds
            == 0
        ):
            payment.status = Payment.Status.REFUNDED
            order_status = OrderStatus.REFUNDED
        else:
            payment.status = Payment.Status.PARTIALLY_REFUNDED
            order_status = OrderStatus.PARTIALLY_REFUNDED
        payment.save(update_fields=("refunded_amount", "status", "updated_at"))
        refund.status = Refund.Status.PROCESSED
        refund.processed_at = timezone.now()
        refund.failure_code = ""
        refund.save(
            update_fields=(
                "status",
                "processed_at",
                "failure_code",
                "updated_at",
            )
        )
        from apps.marketplace.models import OrderReduction

        reduction_pending = OrderReduction.objects.filter(
            order=payment.order,
            status__in=(
                "refunding",
                "refund_pending",
                "manual_review",
                "awaiting_payment",
            ),
        ).exists()
        if not reduction_pending and not refund.recovery_extra_charge_id:
            _set_order_status(
                payment.order,
                order_status,
                "Store-credit refund processed."
                if refund.destination == "wallet"
                else "Provider-confirmed refund processed.",
                actor=actor,
            )
        _transaction_once(
            payment,
            PaymentTransaction.Type.REFUND,
            f"refund-processed-{refund.id}-{source_key}",
            status=PaymentTransaction.Status.SUCCESS,
            provider_reference=refund.provider_refund_id,
            amount=refund.amount,
            currency=refund.currency,
            snapshot={
                "destination": refund.destination,
                "wallet_amount": str(refund.wallet_amount),
                "provider_amount": str(refund.amount - refund.wallet_amount),
            },
        )
        pending_edit = (
            OrderReduction.objects.filter(refund=refund, proposed__full_edit=True)
            .values_list("pk", flat=True)
            .first()
        )
        if pending_edit:
            from apps.marketplace.order_recovery import finish_edit_after_refund

            transaction.on_commit(
                lambda: finish_edit_after_refund(pending_edit), robust=True
            )
        return refund, True


def capture_from_webhook(
    *,
    payment,
    provider_payment_id,
    amount,
    currency,
    status,
    event_id,
):
    result = PaymentVerificationResult(
        provider_order_id=payment.provider_order_id,
        provider_payment_id=provider_payment_id,
        amount=amount,
        currency=currency,
        status=status,
    )
    return _capture_verified(payment.id, result, f"webhook-{event_id}")
