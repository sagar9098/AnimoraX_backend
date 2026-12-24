import uuid
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import urlparse

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.common.db_locks import row_lock_options
from apps.common.media import claim_media_assets
from apps.common.models import MediaAsset
from apps.orders.models import OrderItem, OrderStatus, OrderStatusHistory, SellerOrder
from apps.payments.models import Payment, Refund
from apps.payments.services.processor import PaymentError, create_refund
from apps.shipping.models import Shipment
from apps.shipping.providers.base import ShipmentRequest, ShippingRequest
from apps.shipping.providers.registry import registry
from apps.shipping.services.labels import save_label
from apps.shipping.services.packages import customs_for_items, package_snapshot
from apps.shipping.services.provider_selector import (
    _candidate_providers,
    _capability_error,
)

from .models import (
    ReturnEvidence,
    ReturnItem,
    ReturnReplacement,
    ReturnRequest,
    ReturnStatusHistory,
    ReversePickup,
    ReversePickupAttempt,
)

MONEY = Decimal("0.01")


class ReturnFlowError(Exception):
    pass


class ReturnConflict(ReturnFlowError):
    pass


class ReturnUnavailable(ReturnFlowError):
    pass


def _set_status(return_request, status, actor, note=""):
    if return_request.status == status:
        return
    return_request.status = status
    fields = ["status", "updated_at"]
    timestamp_field = {
        ReturnRequest.Status.APPROVED: "approved_at",
        ReturnRequest.Status.REJECTED: "rejected_at",
        ReturnRequest.Status.RECEIVED: "received_at",
        ReturnRequest.Status.COMPLETED: "completed_at",
    }.get(status)
    if timestamp_field:
        setattr(return_request, timestamp_field, timezone.now())
        fields.append(timestamp_field)
    return_request.save(update_fields=fields)
    ReturnStatusHistory.objects.create(
        return_request=return_request, status=status, actor=actor, note=note
    )


def _policy_snapshot(item):
    snapshot = item.product_snapshot.get("return_policy")
    if snapshot:
        return snapshot
    policy = item.product.category.return_policy if item.product_id else None
    if not policy:
        raise ReturnConflict("This item has no return policy.")
    return {
        "id": str(policy.id),
        "code": policy.code,
        "name": policy.name,
        "return_window_days": policy.return_window_days,
        "refund_allowed": policy.refund_allowed,
        "replacement_allowed": policy.replacement_allowed,
    }


def _delivered_at(seller_order):
    return (
        Shipment.objects.filter(
            seller_order=seller_order,
            status=Shipment.Status.DELIVERED,
            delivered_at__isnull=False,
        )
        .order_by("-delivered_at")
        .values_list("delivered_at", flat=True)
        .first()
        or seller_order.updated_at
    )


def create_return_request(
    *,
    customer,
    seller_order,
    resolution,
    reason,
    customer_note,
    items,
    evidence,
    idempotency_key,
):
    existing = ReturnRequest.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.customer_id != customer.id:
            raise ReturnConflict("The idempotency key belongs to another customer.")
        return existing, False
    try:
        with transaction.atomic():
            suborder = (
                SellerOrder.objects.select_for_update(**row_lock_options())
                .select_related("order")
                .get(pk=seller_order, order__user=customer)
            )
            if suborder.status not in {
                OrderStatus.DELIVERED,
                OrderStatus.PARTIALLY_REFUNDED,
            }:
                raise ReturnConflict("Only delivered seller orders can be returned.")
            item_ids = [row["order_item"] for row in items]
            locked_items = {
                item.id: item
                for item in OrderItem.objects.select_for_update(**row_lock_options())
                .select_related("product__category__return_policy")
                .filter(id__in=item_ids, seller_order=suborder)
            }
            if len(locked_items) != len(set(item_ids)):
                raise ReturnConflict(
                    "Every return item must belong to the seller order."
                )
            result = ReturnRequest.objects.create(
                order=suborder.order,
                seller_order=suborder,
                customer=customer,
                idempotency_key=idempotency_key,
                resolution=resolution,
                reason=reason,
                customer_note=customer_note,
            )
            delivered_at = _delivered_at(suborder)
            for row in items:
                item = locked_items[row["order_item"]]
                quantity = Decimal(row["quantity"])
                policy = _policy_snapshot(item)
                window_days = int(policy.get("return_window_days", 0))
                if window_days <= 0 or timezone.now() > delivered_at + timedelta(
                    days=window_days
                ):
                    raise ReturnConflict("The return window for an item has expired.")
                permission = (
                    policy.get("refund_allowed")
                    if resolution == ReturnRequest.Resolution.REFUND
                    else policy.get("replacement_allowed")
                )
                if not permission:
                    raise ReturnConflict("The selected resolution is not allowed.")
                committed = ReturnItem.objects.filter(order_item=item).exclude(
                    return_request__status=ReturnRequest.Status.REJECTED
                ).aggregate(total=Sum("quantity"))["total"] or Decimal("0.000")
                if committed + quantity > item.quantity:
                    raise ReturnConflict(
                        "Return quantity exceeds the unreturned item quantity."
                    )
                reserved = ReturnItem.objects.filter(order_item=item).exclude(
                    return_request__status=ReturnRequest.Status.REJECTED
                ).aggregate(total=Sum("refund_amount"))["total"] or Decimal("0.00")
                cumulative = (
                    item.total * (committed + quantity) / item.quantity
                ).quantize(MONEY, rounding=ROUND_HALF_UP)
                amount = min(
                    item.total - reserved, max(Decimal("0.00"), cumulative - reserved)
                )
                ReturnItem.objects.create(
                    return_request=result,
                    order_item=item,
                    quantity=quantity,
                    refund_amount=amount,
                    policy_snapshot=policy,
                )
            try:
                assets = claim_media_assets(
                    owner=customer,
                    asset_ids=evidence,
                    purpose=MediaAsset.Purpose.RETURN_EVIDENCE,
                    claim_type="return_evidence",
                    claim_id=result.id,
                )
            except DjangoValidationError as error:
                raise ReturnConflict("; ".join(error.messages)) from error
            ReturnEvidence.objects.bulk_create(
                [ReturnEvidence(return_request=result, asset=asset) for asset in assets]
            )
            ReturnStatusHistory.objects.create(
                return_request=result,
                status=result.status,
                actor=customer,
                note="Customer submitted a return request.",
            )
            suborder.status = OrderStatus.RETURN_REQUESTED
            suborder.save(update_fields=("status", "updated_at"))
            suborder.order.status = OrderStatus.RETURN_REQUESTED
            suborder.order.save(update_fields=("status", "updated_at"))
            OrderStatusHistory.objects.create(
                order=suborder.order,
                seller_order=suborder,
                status=OrderStatus.RETURN_REQUESTED,
                actor=customer,
                note="Customer submitted an item-scoped return request.",
            )
            return result, True
    except IntegrityError:
        existing = ReturnRequest.objects.filter(idempotency_key=idempotency_key).first()
        if existing and existing.customer_id == customer.id:
            return existing, False
        raise


def approve_return(*, return_request, actor, note=""):
    with transaction.atomic():
        locked = ReturnRequest.objects.select_for_update().get(pk=return_request.pk)
        if locked.status != ReturnRequest.Status.REQUESTED:
            raise ReturnConflict("Only a requested return can be approved.")
        locked.review_note = note
        locked.save(update_fields=("review_note", "updated_at"))
        _set_status(locked, ReturnRequest.Status.APPROVED, actor, note or "Approved.")
        locked.seller_order.status = OrderStatus.RETURN_APPROVED
        locked.seller_order.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=locked.order,
            seller_order=locked.seller_order,
            status=OrderStatus.RETURN_APPROVED,
            actor=actor,
            note="Return request approved.",
        )
        return locked


def reject_return(*, return_request, actor, note=""):
    if not note.strip():
        raise ReturnConflict("A rejection note is required.")
    with transaction.atomic():
        locked = ReturnRequest.objects.select_for_update().get(pk=return_request.pk)
        if locked.status != ReturnRequest.Status.REQUESTED:
            raise ReturnConflict("Only a requested return can be rejected.")
        locked.review_note = note
        locked.save(update_fields=("review_note", "updated_at"))
        _set_status(locked, ReturnRequest.Status.REJECTED, actor, note)
        return locked


def _shipping_inputs(return_request):
    weight = Decimal("0.000")
    lengths, widths, heights, payload = [], [], [], []
    for returned in return_request.items.select_related("order_item__variant"):
        item, variant = returned.order_item, returned.order_item.variant
        snapshot = item.variant_snapshot
        item_weight = (
            getattr(variant, "weight", None) if variant else None
        ) or snapshot.get("weight")
        if item_weight is None or Decimal(item_weight) <= 0:
            raise ReturnConflict("A returned item has no positive shipping weight.")
        weight += Decimal(item_weight) * returned.quantity
        for name, target in (
            ("length", lengths),
            ("width", widths),
            ("height", heights),
        ):
            value = (getattr(variant, name, None) if variant else None) or snapshot.get(
                name
            )
            if value:
                target.append(
                    Decimal(value) * returned.quantity
                    if name == "height"
                    else Decimal(value)
                )
        payload.append(
            {
                "order_item_id": str(item.id),
                "sku": snapshot.get("sku", ""),
                "quantity": str(returned.quantity),
                "name": item.product_snapshot.get("name", ""),
                "unit_price": str(item.unit_price),
                "weight": str(item_weight),
                "hs_code": snapshot.get("hs_code", "")
                or getattr(variant, "hs_code", ""),
                "country_of_origin": snapshot.get("country_of_origin", "")
                or getattr(variant, "country_of_origin", ""),
            }
        )
    return weight, lengths, widths, heights, tuple(payload)


def _warehouse_destination(warehouse):
    from apps.shipping.services.packages import warehouse_address

    return warehouse_address(warehouse)


def create_reverse_pickup(*, return_request, actor, idempotency_key):
    existing = ReversePickup.objects.filter(return_request=return_request).first()
    if existing:
        if existing.idempotency_key != idempotency_key:
            raise ReturnConflict("This return already has a reverse pickup.")
        if (
            existing.status != ReversePickup.Status.FAILED
            or not existing.provider_snapshot.get("native_booking")
        ):
            return existing, False
        if return_request.status != ReturnRequest.Status.APPROVED:
            raise ReturnConflict("Approve the return before reverse pickup.")
        with transaction.atomic():
            pickup = ReversePickup.objects.select_for_update().get(pk=existing.pk)
            if pickup.status != ReversePickup.Status.FAILED:
                return pickup, False
            pickup.status = ReversePickup.Status.CREATING
            pickup.save(update_fields=["status", "updated_at"])
    if return_request.status != ReturnRequest.Status.APPROVED:
        raise ReturnConflict("Approve the return before reverse pickup.")
    if not existing:
        pickup = ReversePickup.objects.create(
            return_request=return_request, idempotency_key=idempotency_key
        )
    suborder = return_request.seller_order
    weight, lengths, widths, heights, items = _shipping_inputs(return_request)
    origin = dict(return_request.order.address_snapshot)
    declared_value = return_request.items.aggregate(total=Sum("refund_amount"))["total"]
    rate_request = ShippingRequest(
        currency=return_request.order.currency,
        items=items,
        warehouse=suborder.warehouse,
        destination=origin,
        weight=weight,
        length=max(lengths) if lengths else None,
        width=max(widths) if widths else None,
        height=sum(heights) if heights else None,
        declared_value=declared_value,
        reverse=True,
    )
    last_error = "no_reverse_provider"
    for provider, reason in _candidate_providers(rate_request):
        booking = pickup.provider_snapshot.get("native_booking", {})
        if booking and booking.get("provider") != str(provider.pk):
            continue
        capability_error = _capability_error(provider, rate_request)
        if capability_error:
            ReversePickupAttempt.objects.create(
                reverse_pickup=pickup,
                provider=provider,
                outcome=ReversePickupAttempt.Outcome.UNSUPPORTED,
                safe_error_code=capability_error,
                selection_reason=reason,
            )
            last_error = capability_error
            continue
        try:
            adapter = registry.get(provider.adapter_code)
            if not adapter.check_health(provider):
                raise ReturnUnavailable("health_check_failed")
            rate = adapter.get_rate(provider, rate_request)
            if rate.currency.upper() != return_request.order.currency.upper():
                raise ReturnUnavailable("shipping_currency_mismatch")
            if not rate.serviceable or rate.rate is None:
                raise ReturnUnavailable(rate.error_code or "not_serviceable")
            created = adapter.create_shipment(
                provider,
                ShipmentRequest(
                    internal_shipment_id=str(pickup.id),
                    seller_order=suborder,
                    warehouse=suborder.warehouse,
                    origin=origin,
                    destination=_warehouse_destination(suborder.warehouse),
                    items=items,
                    declared_value=declared_value,
                    reverse=True,
                    packages=(
                        package_snapshot(
                            weight,
                            max(lengths) if lengths else None,
                            max(widths) if widths else None,
                            sum(heights) if heights else None,
                        ),
                    ),
                    customs=customs_for_items(
                        items,
                        origin,
                        _warehouse_destination(suborder.warehouse),
                        return_request.order.currency,
                    ),
                ),
            )
            if not created.provider_shipment_id or not created.tracking_number:
                raise ReturnUnavailable("invalid_shipment_response")
            if created.label_url and urlparse(created.label_url).scheme != "https":
                raise ReturnUnavailable("invalid_label_url")
        except Exception as error:
            last_error = getattr(error, "code", None) or (
                str(error) if isinstance(error, ReturnUnavailable) else "provider_error"
            )
            ReversePickupAttempt.objects.create(
                reverse_pickup=pickup,
                provider=provider,
                outcome=ReversePickupAttempt.Outcome.ERROR,
                safe_error_code=last_error,
                selection_reason=reason,
            )
            pickup.refresh_from_db(fields=["provider_snapshot"])
            if pickup.provider_snapshot.get("native_booking"):
                break
            continue
        pickup.refresh_from_db(fields=["provider_snapshot"])
        pickup.provider = provider
        pickup.account = getattr(provider, "shipping_account", None)
        pickup.status = ReversePickup.Status.LABEL_READY
        pickup.provider_shipment_id = created.provider_shipment_id
        pickup.tracking_number = created.tracking_number
        pickup.label_url = created.label_url
        save_label(created, reverse_pickup=pickup)
        pickup.label_format = created.label_format
        pickup.rate = rate.rate
        pickup.currency = rate.currency
        pickup.failure_code = ""
        pickup.save()
        ReversePickupAttempt.objects.create(
            reverse_pickup=pickup,
            provider=provider,
            outcome=ReversePickupAttempt.Outcome.CREATED,
            rate=rate.rate,
            selection_reason=reason,
        )
        _set_status(
            return_request,
            ReturnRequest.Status.PICKUP_CREATED,
            actor,
            "Reverse pickup label created.",
        )
        return pickup, True
    pickup.status = ReversePickup.Status.FAILED
    pickup.failure_code = last_error
    pickup.save(update_fields=("status", "failure_code", "updated_at"))
    raise ReturnUnavailable("No shipping provider could create the reverse pickup.")


def mark_return_received(*, return_request, actor):
    with transaction.atomic():
        locked = ReturnRequest.objects.select_for_update().get(pk=return_request.pk)
        if locked.status not in {
            ReturnRequest.Status.APPROVED,
            ReturnRequest.Status.PICKUP_CREATED,
        }:
            raise ReturnConflict("Only an approved return can be received.")
        try:
            pickup = locked.reverse_pickup
        except ReversePickup.DoesNotExist:
            pickup = None
        if pickup:
            pickup.status = ReversePickup.Status.RECEIVED
            pickup.save(update_fields=("status", "updated_at"))
        _set_status(locked, ReturnRequest.Status.RECEIVED, actor, "Items received.")
        return locked


def process_return_refund(
    *, return_request, actor, idempotency_key, manual_reference=""
):
    if return_request.resolution != ReturnRequest.Resolution.REFUND:
        raise ReturnConflict("This return was approved for replacement.")
    if return_request.status not in {
        ReturnRequest.Status.RECEIVED,
        ReturnRequest.Status.REFUND_PENDING,
    }:
        raise ReturnConflict("Receive the returned items before refunding.")
    try:
        payment = Payment.objects.get(order=return_request.order)
    except Payment.DoesNotExist as error:
        raise ReturnConflict("The order has no refundable online payment.") from error
    amount = return_request.items.aggregate(total=Sum("refund_amount"))["total"]
    try:
        refund, created = create_refund(
            payment_id=payment.id,
            manual_reference=manual_reference,
            amount=amount,
            reason=f"Return {return_request.id}: {return_request.reason}"[:255],
            idempotency_key=idempotency_key,
            actor=actor,
        )
    except PaymentError as error:
        raise ReturnConflict(str(error)) from error
    with transaction.atomic():
        locked = ReturnRequest.objects.select_for_update().get(pk=return_request.pk)
        locked.refund = refund
        locked.save(update_fields=("refund", "updated_at"))
        target = (
            ReturnRequest.Status.COMPLETED
            if refund.status == Refund.Status.PROCESSED
            else ReturnRequest.Status.REFUND_PENDING
        )
        _set_status(locked, target, actor, "Exact item refund submitted.")
        seller_total = locked.seller_order.items.aggregate(total=Sum("total"))["total"]
        processed_total = ReturnItem.objects.filter(
            return_request__seller_order=locked.seller_order,
            return_request__refund__status=Refund.Status.PROCESSED,
        ).aggregate(total=Sum("refund_amount"))["total"] or Decimal("0.00")
        seller_status = (
            OrderStatus.REFUNDED
            if processed_total >= seller_total
            else OrderStatus.PARTIALLY_REFUNDED
        )
        locked.seller_order.status = seller_status
        locked.seller_order.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=locked.order,
            seller_order=locked.seller_order,
            status=seller_status,
            actor=actor,
            note=f"Return refund processed for {amount} {refund.currency}.",
        )
        return locked, created


def process_replacement(*, return_request, actor, idempotency_key):
    if return_request.resolution != ReturnRequest.Resolution.REPLACEMENT:
        raise ReturnConflict("This return was approved for refund.")
    existing = ReturnReplacement.objects.filter(return_request=return_request).first()
    if existing:
        if existing.idempotency_key != idempotency_key:
            raise ReturnConflict("This return already has a replacement.")
        return return_request, False
    if return_request.status != ReturnRequest.Status.RECEIVED:
        raise ReturnConflict("Receive the returned items before replacement.")
    with transaction.atomic():
        locked = ReturnRequest.objects.select_for_update().get(pk=return_request.pk)
        replacement = ReturnReplacement.objects.create(
            return_request=locked,
            idempotency_key=idempotency_key,
            reference=f"AX-REP-{uuid.uuid4().hex[:20].upper()}",
            item_snapshot=[
                {
                    "order_item": str(item.order_item_id),
                    "quantity": str(item.quantity),
                }
                for item in locked.items.all()
            ],
            completed_at=timezone.now(),
        )
        _set_status(
            locked,
            ReturnRequest.Status.COMPLETED,
            actor,
            f"Replacement {replacement.reference} created.",
        )
        return locked, True
