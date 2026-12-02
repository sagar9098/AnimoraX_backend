"""Standalone order-difference gateway receipts; never credits a wallet."""

from copy import copy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.inventory.services.stock import reserve_inventory_for_checkout
from apps.payments.models import Refund
from apps.payments.providers.base import PaymentProviderError
from apps.payments.providers.registry import registry

from .funding import HOSTED_ADAPTERS
from .models import OrderExtraCharge, OrderReduction, OrderRefundPart


def context(charge):
    order = charge.change.order
    return SimpleNamespace(
        id=charge.pk,
        order_id=order.pk,
        order=order,
        amount=charge.amount,
        currency=charge.currency,
        attempt_count=1,
        provider_order_id=charge.provider_order_id,
        provider_payment_id=charge.provider_payment_id,
    )


@transaction.atomic
def approve_gateway_change(row, actor, note):
    if row.refund_amount >= 0 or row.proposed.get("extra_payment_method") != "gateway":
        raise ValidationError(
            "This request did not authorize an additional gateway payment."
        )
    targets = {item["id"]: Decimal(item["quantity"]) for item in row.proposed["items"]}
    holds = []
    for part in row.order.seller_orders.all():
        for item in part.items.select_related("inventory_reservation__inventory"):
            delta = targets[str(item.pk)] - item.quantity
            if delta > 0:
                reservation = reserve_inventory_for_checkout(
                    inventory=item.inventory_reservation.inventory,
                    quantity=delta,
                    customer=row.order.user,
                    idempotency_key=f"extra-hold-{row.pk}-{item.pk}",
                    reference_id=str(row.pk),
                    expires_at=None,
                )
                holds.append(str(reservation.pk))
    row.stock_holds = holds
    row.reviewed_by = actor
    row.note = note
    row.status = "awaiting_payment"
    from .policies import business_settings

    row.payment_deadline = timezone.now() + timedelta(
        minutes=business_settings().extra_payment_timeout_minutes
    )
    row.save(
        update_fields=(
            "stock_holds",
            "reviewed_by",
            "note",
            "status",
            "payment_deadline",
            "updated_at",
        )
    )
    return row


def start_charge(row_id, user, provider):
    from apps.payments.services.processor import _provider_supports_order

    from .policies import require_feature

    require_feature("online_payment_enabled")
    with transaction.atomic():
        row = (
            OrderReduction.objects.select_for_update()
            .select_related("order")
            .get(pk=row_id, order__user=user)
        )
        if row.payment_deadline and row.payment_deadline <= timezone.now():
            raise ValidationError(
                "This extra-payment deadline expired. Await recovery before editing again."
            )
        if (
            row.status != "awaiting_payment"
            or row.proposed.get("extra_payment_method") != "gateway"
        ):
            raise ValidationError(
                "The approved change is not awaiting a gateway payment."
            )
        if (
            not provider.is_active
            or provider.adapter_code not in HOSTED_ADAPTERS
            or not _provider_supports_order(provider, row.order)
        ):
            raise ValidationError("Choose an available hosted gateway for this order.")
        previous = OrderExtraCharge.objects.filter(change=row).first()
        if previous:
            if previous.provider_id != provider.pk:
                raise ValidationError(
                    "This change already has a payment at another gateway."
                )
            return previous
        charge = OrderExtraCharge.objects.create(
            change=row,
            provider=provider,
            amount=-row.refund_amount,
            currency=row.order.currency,
        )
    runtime = copy(provider)
    runtime.configuration = dict(provider.configuration)
    origin = urlsplit(runtime.configuration.get("return_url", ""))
    if not origin.hostname:
        OrderExtraCharge.objects.filter(pk=charge.pk).update(status="unknown")
        raise ValidationError("Configure the gateway return URL first.")
    return_url = urlunsplit(
        origin._replace(
            path=f"/account/orders/{row.order_id}",
            query=f"order_change={row.pk}",
            fragment="",
        )
    )
    runtime.configuration.update(return_url=return_url, cancel_url=return_url)
    try:
        result = registry.get(provider.adapter_code).create_order(
            runtime, context(charge)
        )
        if (
            result.amount != charge.amount
            or result.currency.upper() != charge.currency
            or not result.provider_order_id
            or not result.checkout_url
        ):
            raise PaymentProviderError("invalid_extra_payment")
        with transaction.atomic():
            locked = OrderExtraCharge.objects.select_for_update().get(pk=charge.pk)
            if locked.status in {"initializing", "unknown"}:
                locked.status = "created"
            locked.provider_order_id = result.provider_order_id
            locked.checkout_url = result.checkout_url
            locked.save(
                update_fields=(
                    "status",
                    "provider_order_id",
                    "checkout_url",
                    "updated_at",
                )
            )
        return locked
    except Exception as error:
        OrderExtraCharge.objects.filter(pk=charge.pk).exclude(
            status__in=("captured", "expired")
        ).update(status="unknown")
        raise ValidationError(
            "The extra-payment outcome needs provider review; "
            "do not start another charge."
        ) from error


@transaction.atomic
def capture_charge(
    *, charge_id, amount, currency, provider_payment_id, provider_order_id
):
    from apps.orders.models import Order
    from apps.payments.models import Payment

    from .order_reductions import finalize_reduction

    initial = OrderExtraCharge.objects.select_related("change").get(pk=charge_id)
    Payment.objects.select_for_update().get(order_id=initial.change.order_id)
    Order.objects.select_for_update().get(pk=initial.change.order_id)
    OrderReduction.objects.select_for_update().get(pk=initial.change_id)
    charge = (
        OrderExtraCharge.objects.select_for_update()
        .select_related("change__order")
        .get(pk=charge_id)
    )
    if (
        charge.amount != Decimal(amount)
        or charge.currency != currency.upper()
        or not provider_payment_id
        or charge.provider_order_id != provider_order_id
    ):
        raise ValidationError(
            "The gateway receipt does not match the approved order difference."
        )
    if charge.status == "captured":
        if charge.provider_payment_id != provider_payment_id:
            raise ValidationError(
                "This difference was already captured with another reference."
            )
        return charge
    if charge.status not in ("created", "unknown", "expired", "initializing"):
        raise ValidationError("The extra payment is not ready for capture.")
    charge.status = "captured"
    charge.captured_at = timezone.now()
    charge.provider_payment_id = provider_payment_id
    charge.save(
        update_fields=("status", "provider_payment_id", "captured_at", "updated_at")
    )
    from .order_recovery import expire_change, refund_expired_charge

    row = OrderReduction.objects.select_for_update().get(pk=charge.change_id)
    late = row.stock_released_at is not None or row.status in {"expired", "rejected"}
    if not late and row.payment_deadline and row.payment_deadline <= timezone.now():
        # The captured row is temporarily marked unknown so expiry can release its holds.
        charge.status = "unknown"
        charge.save(update_fields=("status", "updated_at"))
        expire_change(row.pk)
        charge.status = "captured"
        charge.save(update_fields=("status", "updated_at"))
        row.refresh_from_db()
        late = bool(row.stock_released_at)
    if late:
        transaction.on_commit(lambda: refund_expired_charge(charge.pk), robust=True)
        return charge
    # Preserve the verified receipt even if applying an invoice/stock change fails.
    try:
        with transaction.atomic():
            finalize_reduction(charge.change_id, charge.change.reviewed_by)
    except Exception:
        OrderReduction.objects.filter(pk=charge.change_id).update(
            status="manual_review",
            note="Extra payment verified; application needs review. "
            "Do not charge again.",
        )
    return charge


def verify_charge(charge):
    if charge.status == "captured":
        return charge
    try:
        result = registry.get(charge.provider.adapter_code).verify_payment(
            charge.provider, context(charge), charge.provider_order_id, ""
        )
        if result.status != "captured":
            raise PaymentProviderError("not_captured")
    except Exception as error:
        raise ValidationError(
            "The gateway has not confirmed this extra payment."
        ) from error
    return capture_charge(
        charge_id=charge.pk,
        amount=result.amount,
        currency=result.currency,
        provider_payment_id=result.provider_payment_id,
        provider_order_id=result.provider_order_id,
    )


def reserve_refund_parts(refund, payment, remaining):
    """Called with the original payment locked, before any provider I/O."""
    extra = Decimal(0)
    for charge in (
        OrderExtraCharge.objects.select_for_update()
        .filter(change__order=payment.order, status="captured")
        .order_by("created_at", "pk")
    ):
        committed = OrderRefundPart.objects.filter(
            charge=charge, refund__status__in=("pending", "processed")
        ).aggregate(total=Sum("amount"))["total"] or Decimal(0)
        amount = min(remaining, max(Decimal(0), charge.amount - committed))
        if amount:
            OrderRefundPart.objects.create(
                refund=refund, charge=charge, provider=charge.provider, amount=amount
            )
            extra += amount
            remaining -= amount
    if remaining:
        OrderRefundPart.objects.create(
            refund=refund, provider=payment.provider, amount=remaining
        )
    refund.supplemental_amount = extra
    refund.save(update_fields=("supplemental_amount", "updated_at"))


def dispatch_refund_parts(refund, payment):
    from apps.payments.services.processor import (
        PaymentGatewayUnavailable,
        complete_refund,
    )

    for part in refund.gateway_parts.select_related(
        "provider", "charge__change__order"
    ).order_by("pk"):
        if part.status == "processed":
            continue
        source = context(part.charge) if part.charge_id else payment
        provider_refund = SimpleNamespace(
            id=part.pk,
            amount=part.amount,
            currency=refund.currency,
            reason=refund.reason,
            manual_reference=refund.manual_reference,
        )
        try:
            result = registry.get(part.provider.adapter_code).create_refund(
                part.provider, source, provider_refund
            )
            if (
                result.amount != part.amount
                or result.currency.upper() != refund.currency
                or not result.provider_refund_id
            ):
                raise PaymentProviderError("invalid_refund_component")
        except Exception as error:
            # Root remains pending and reserves every component against replay.
            Refund.objects.filter(pk=refund.pk).update(
                failure_code="component_outcome_unknown"
            )
            raise PaymentGatewayUnavailable(
                "A component refund needs provider review; do not refund again."
            ) from error
        OrderRefundPart.objects.filter(pk=part.pk).exclude(status="processed").update(
            provider_refund_id=result.provider_refund_id,
            status="processed" if result.status == "processed" else "pending",
        )
    if not refund.gateway_parts.exclude(status="processed").exists():
        return complete_refund(refund_id=refund.pk, source_key=f"parts-{refund.pk}")[
            0
        ], True
    return refund, True


@transaction.atomic
def complete_refund_part(part_id, amount, currency):
    from apps.payments.services.processor import complete_refund

    root_id = OrderRefundPart.objects.values_list("refund_id", flat=True).get(
        pk=part_id
    )
    Refund.objects.select_for_update().get(pk=root_id)
    part = (
        OrderRefundPart.objects.select_for_update()
        .select_related("refund")
        .get(pk=part_id)
    )
    if part.amount != Decimal(amount) or part.refund.currency != currency.upper():
        raise ValidationError(
            "The refund callback does not match its gateway component."
        )
    if part.status != "processed":
        part.status = "processed"
        part.save(update_fields=("status", "updated_at"))
    if not part.refund.gateway_parts.exclude(status="processed").exists():
        complete_refund(refund_id=part.refund_id, source_key=f"parts-{part.refund_id}")
