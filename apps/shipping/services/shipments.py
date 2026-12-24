import hashlib
import time
import uuid
from dataclasses import replace
from decimal import Decimal
from urllib.parse import urlparse

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.common.db_locks import row_lock_options
from apps.marketplace.policies import business_settings
from apps.orders.models import (
    OrderStatus,
    OrderStatusHistory,
    SellerOrder,
)
from apps.shipping.models import (
    Shipment,
    ShipmentItem,
    ShipmentTrackingEvent,
    ShippingMethod,
    ShippingProviderAttempt,
)
from apps.shipping.providers.base import ShipmentRequest, ShippingRequest
from apps.shipping.providers.registry import registry
from apps.shipping.services.provider_selector import (
    _candidate_providers,
    _capability_error,
)

from .accounts import bind_account
from .labels import save_label
from .packages import customs_for_items, package_snapshot, warehouse_address


class ShipmentError(Exception):
    pass


class ShipmentConflict(ShipmentError):
    pass


class ShipmentOwnershipError(ShipmentError):
    pass


class ShipmentUnavailable(ShipmentError):
    pass


STATUS_ORDER = {
    Shipment.Status.CREATING: 0,
    Shipment.Status.CREATED: 1,
    Shipment.Status.LABEL_READY: 2,
    Shipment.Status.PICKED_UP: 3,
    Shipment.Status.IN_TRANSIT: 4,
    Shipment.Status.OUT_FOR_DELIVERY: 5,
    Shipment.Status.DELIVERED: 6,
}
ORDER_STATUS_BY_SHIPMENT = {
    Shipment.Status.CREATED: OrderStatus.READY_FOR_PICKUP,
    Shipment.Status.LABEL_READY: OrderStatus.READY_FOR_PICKUP,
    Shipment.Status.PICKED_UP: OrderStatus.SHIPPED,
    Shipment.Status.IN_TRANSIT: OrderStatus.IN_TRANSIT,
    Shipment.Status.OUT_FOR_DELIVERY: OrderStatus.OUT_FOR_DELIVERY,
    Shipment.Status.DELIVERED: OrderStatus.DELIVERED,
    Shipment.Status.DELIVERY_FAILED: OrderStatus.DELIVERY_FAILED,
    Shipment.Status.CANCELLED: OrderStatus.PACKED,
}


def _normalize_status(value):
    aliases = {
        "ready_for_pickup": Shipment.Status.LABEL_READY,
        "shipped": Shipment.Status.PICKED_UP,
        "in-transit": Shipment.Status.IN_TRANSIT,
        "out-for-delivery": Shipment.Status.OUT_FOR_DELIVERY,
        "failed": Shipment.Status.DELIVERY_FAILED,
    }
    normalized = str(value).strip().casefold().replace(" ", "_")
    normalized = aliases.get(normalized, normalized)
    if normalized not in Shipment.Status.values:
        raise ShipmentConflict("Provider returned an unknown shipment status.")
    return normalized


def _item_shipping_value(item, name):
    snapshot_value = item.variant_snapshot.get(name)
    if snapshot_value is not None:
        return Decimal(snapshot_value)
    if item.variant_id:
        value = getattr(item.variant, name)
        if value is not None:
            return Decimal(value)
    value = item.variant_snapshot.get(name)
    return Decimal(value) if value is not None else None


def _shipment_inputs(seller_order):
    items = list(seller_order.items.select_related("variant").order_by("created_at"))
    if not items:
        raise ShipmentConflict("Seller order has no items.")
    weight = Decimal("0.000")
    lengths = []
    widths = []
    heights = []
    payload_items = []
    for item in items:
        requires_shipping = item.variant_snapshot.get("requires_shipping", True)
        if not requires_shipping:
            continue
        item_weight = _item_shipping_value(item, "weight")
        if item_weight is None or item_weight <= 0:
            raise ShipmentConflict(
                f"Order item {item.id} has no positive shipping weight."
            )
        weight += item_weight * item.quantity
        for name, target in (
            ("length", lengths),
            ("width", widths),
            ("height", heights),
        ):
            value = _item_shipping_value(item, name)
            if value:
                target.append(value * item.quantity if name == "height" else value)
        payload_items.append(
            {
                "order_item_id": str(item.id),
                "sku": item.variant_snapshot.get("sku", ""),
                "name": item.product_snapshot.get("name", ""),
                "quantity": str(item.quantity),
                "unit_price": str(item.unit_price),
                "total": str(item.total),
                "weight": str(item_weight),
                "hs_code": item.variant_snapshot.get("hs_code", "")
                or getattr(item.variant, "hs_code", ""),
                "country_of_origin": item.variant_snapshot.get("country_of_origin", "")
                or getattr(item.variant, "country_of_origin", ""),
            }
        )
    if not payload_items:
        raise ShipmentConflict("This seller order does not require shipping.")
    destination = dict(seller_order.delivery_address)
    destination["country_code"] = destination["country_code"].upper()
    rate_request = ShippingRequest(
        items=tuple(payload_items),
        warehouse=seller_order.warehouse,
        destination=destination,
        weight=weight,
        length=max(lengths) if lengths else None,
        width=max(widths) if widths else None,
        height=sum(heights) if heights else None,
        declared_value=seller_order.grand_total,
        currency=seller_order.order.currency,
        cod=seller_order.order.payment_method == "cod",
    )
    return rate_request, tuple(payload_items)


def _provider_candidates(rate_request, preferred_provider=None):
    ordered = []
    if preferred_provider and preferred_provider.is_active:
        try:
            ordered.append(
                (
                    bind_account(preferred_provider, rate_request.warehouse.seller_id),
                    "preferred_quote",
                )
            )
        except Exception as error:
            if getattr(error, "code", "") != "shipping_account_unavailable":
                raise
    ordered.extend(_candidate_providers(rate_request))
    methods = ShippingMethod.objects.filter(seller=rate_request.warehouse.seller)
    if methods.exists():
        allowed = {
            method.provider_id
            for method in methods.filter(
                is_active=True, zone__is_active=True
            ).select_related("zone")
            if method.zone.matches(rate_request.destination)
        }
        ordered = [
            (provider, reason) for provider, reason in ordered if provider.id in allowed
        ]
    seen = set()
    return [
        (provider, reason)
        for provider, reason in ordered
        if not (provider.id in seen or seen.add(provider.id))
    ]


def _attempt(
    *,
    shipment,
    provider,
    rate_request,
    outcome,
    reason,
    duration_ms,
    error_code="",
    rate=None,
):
    return ShippingProviderAttempt.objects.create(
        request_id=uuid.uuid4(),
        provider=provider,
        warehouse=rate_request.warehouse,
        seller=rate_request.warehouse.seller,
        shipment=shipment,
        kind=ShippingProviderAttempt.Kind.SHIPMENT_CREATE,
        outcome=outcome,
        destination=rate_request.destination,
        requested_capabilities={
            "cod": rate_request.cod,
            "weight": str(rate_request.weight),
        },
        rate=rate,
        safe_error_code=error_code,
        selection_reason=reason,
        duration_ms=duration_ms,
    )


def _sync_parent_order(order):
    statuses = list(order.seller_orders.values_list("status", flat=True))
    if not statuses:
        return
    target = None
    if all(status == OrderStatus.CANCELLED for status in statuses):
        target = OrderStatus.CANCELLED
    elif all(status == OrderStatus.DELIVERED for status in statuses):
        target = OrderStatus.DELIVERED
    elif len(set(statuses)) == 1:
        target = statuses[0]
    if target and order.status != target:
        order.status = target
        order.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=order,
            status=target,
            note="Parent order synchronized from seller shipment states.",
        )


def _set_seller_order_status(seller_order, status, note, actor=None):
    if seller_order.status == status:
        return
    seller_order.status = status
    seller_order.save(update_fields=("status", "updated_at"))
    OrderStatusHistory.objects.create(
        order=seller_order.order,
        seller_order=seller_order,
        status=status,
        actor=actor,
        note=note,
    )
    _sync_parent_order(seller_order.order)


def pack_seller_order(*, seller_order, actor):
    with transaction.atomic():
        locked = (
            SellerOrder.objects.select_for_update(**row_lock_options())
            .select_related("order")
            .get(pk=seller_order.pk)
        )
        if locked.seller_id != actor.id:
            raise ShipmentOwnershipError("Use a seller order owned by this seller.")
        if locked.status == OrderStatus.PACKED:
            return locked, False
        if locked.status not in {
            OrderStatus.CONFIRMED,
            OrderStatus.PROCESSING,
        }:
            raise ShipmentConflict("Only a confirmed order can be packed.")
        _set_seller_order_status(
            locked,
            OrderStatus.PACKED,
            "Seller packed the order.",
            actor=actor,
        )
        return locked, True


def _create_with_fallback(shipment, preferred_provider=None, override_reason=""):
    seller_order = (
        SellerOrder.objects.select_related(
            "order",
            "warehouse",
            "seller",
            "shipping_quote__provider",
        )
        .prefetch_related("items__variant")
        .get(pk=shipment.seller_order_id)
    )
    try:
        rate_request, items = _shipment_inputs(seller_order)
    except (ShipmentConflict, KeyError, AttributeError, ArithmeticError) as error:
        # Bad order data must not leave the shipment stuck in "creating", which
        # would block every retry for this seller order.
        _mark_failed(
            shipment,
            "invalid_shipment_data"
            if not isinstance(error, ShipmentConflict)
            else "shipment_data_incomplete",
        )
        if isinstance(error, ShipmentConflict):
            raise
        raise ShipmentConflict(
            "The order's delivery address or package data is incomplete."
        ) from error
    if seller_order.shipping_quote_id:
        rate_request = replace(
            rate_request, service_code=seller_order.shipping_quote.service_code
        )
    provider_preference = preferred_provider or (
        seller_order.shipping_quote.provider if seller_order.shipping_quote_id else None
    )
    last_error = "no_provider_available"
    booking = shipment.provider_snapshot.get("native_booking", {})
    for provider, reason in _provider_candidates(
        rate_request,
        provider_preference,
    ):
        if booking and booking.get("provider") != str(provider.pk):
            continue
        started = time.monotonic()
        capability_error = _capability_error(provider, rate_request)
        if capability_error:
            _attempt(
                shipment=shipment,
                provider=provider,
                rate_request=rate_request,
                outcome=ShippingProviderAttempt.Outcome.UNSUPPORTED,
                reason=reason,
                duration_ms=0,
                error_code=capability_error,
            )
            last_error = capability_error
            continue
        try:
            adapter = registry.get(provider.adapter_code)
            service_code = (
                rate_request.service_code
                if seller_order.shipping_quote_id
                and seller_order.shipping_quote.provider_id == provider.id
                else ""
            )
            if not adapter.check_health(provider):
                raise ShipmentUnavailable("health_check_failed")
            rate_result = adapter.get_rate(
                provider, replace(rate_request, service_code=service_code)
            )
            if rate_result.currency.upper() != seller_order.order.currency.upper():
                raise ShipmentUnavailable("shipping_currency_mismatch")
            if not rate_result.serviceable or rate_result.rate is None:
                raise ShipmentUnavailable(rate_result.error_code or "not_serviceable")
            request = ShipmentRequest(
                internal_shipment_id=str(shipment.id),
                seller_order=seller_order,
                warehouse=seller_order.warehouse,
                origin=warehouse_address(seller_order.warehouse),
                destination=rate_request.destination,
                items=items,
                declared_value=seller_order.grand_total,
                cod=rate_request.cod,
                service_code=service_code,
                packages=(
                    package_snapshot(
                        rate_request.weight,
                        rate_request.length,
                        rate_request.width,
                        rate_request.height,
                    ),
                ),
                customs=customs_for_items(
                    items,
                    {"country_code": seller_order.warehouse.country_code},
                    rate_request.destination,
                    seller_order.order.currency,
                ),
            )
            result = adapter.create_shipment(provider, request)
            normalized_status = _normalize_status(result.status)
            if not result.provider_shipment_id or not result.tracking_number:
                raise ShipmentConflict("Provider shipment references are missing.")
            if result.label_url and urlparse(result.label_url).scheme != "https":
                raise ShipmentConflict("Provider label URL must use HTTPS.")
        except Exception as error:
            error_code = getattr(error, "code", None) or (
                str(error)
                if isinstance(error, ShipmentUnavailable)
                else "provider_error"
            )
            last_error = error_code
            _attempt(
                shipment=shipment,
                provider=provider,
                rate_request=rate_request,
                outcome=ShippingProviderAttempt.Outcome.ERROR,
                reason=reason,
                duration_ms=int((time.monotonic() - started) * 1000),
                error_code=error_code,
            )
            shipment.refresh_from_db(fields=["provider_snapshot"])
            if shipment.provider_snapshot.get("native_booking"):
                # The carrier may already have accepted a booking. Switching carriers
                # could dispatch the same order twice; resume/reconcile this one.
                break
            continue
        with transaction.atomic():
            locked = Shipment.objects.select_for_update().get(pk=shipment.pk)
            if locked.status not in {
                Shipment.Status.CREATING,
                Shipment.Status.FAILED,
            }:
                return locked, False
            locked.provider = provider
            locked.account = getattr(provider, "shipping_account", None)
            locked.package_snapshot = request.packages[0]
            locked.customs = request.customs
            for item in items:
                ShipmentItem.objects.get_or_create(
                    shipment=locked,
                    order_item_id=item["order_item_id"],
                    defaults={"quantity": item["quantity"], "snapshot": item},
                )
            locked.source_quote = (
                seller_order.shipping_quote
                if seller_order.shipping_quote_id
                and seller_order.shipping_quote.provider_id == provider.id
                else None
            )
            locked.status = normalized_status
            if (
                locked.delivery_verification_required
                and normalized_status == Shipment.Status.DELIVERED
            ):
                locked.status = Shipment.Status.OUT_FOR_DELIVERY
            locked.provider_shipment_id = result.provider_shipment_id
            locked.tracking_number = result.tracking_number
            locked.provider_snapshot = {
                **locked.provider_snapshot,
                "id": str(provider.id),
                "code": provider.code,
                "name": provider.name,
                "adapter_code": provider.adapter_code,
            }
            locked.provider_rate = rate_result.rate
            locked.selection_reason = (
                f"admin_override:{override_reason}" if override_reason else reason
            )
            locked.failure_code = ""
            locked.label_url = result.label_url
            label = save_label(result, shipment=locked)
            if label:
                locked.label_url = ""
            locked.label_format = result.label_format
            locked.estimated_delivery_at = result.estimated_delivery_at
            created_event_at = timezone.now()
            locked.last_tracking_event_at = created_event_at
            locked.save()
            ShipmentTrackingEvent.objects.create(
                shipment=locked,
                provider_event_id=f"shipment-created-{locked.id}",
                status=locked.status,
                occurred_at=created_event_at,
                description="Shipment and label created.",
            )
            _attempt(
                shipment=locked,
                provider=provider,
                rate_request=rate_request,
                outcome=ShippingProviderAttempt.Outcome.CREATED,
                reason=locked.selection_reason,
                duration_ms=int((time.monotonic() - started) * 1000),
                rate=rate_result.rate,
            )
            _set_seller_order_status(
                seller_order,
                OrderStatus.READY_FOR_PICKUP,
                "Shipment created and label is ready.",
            )
            return locked, True
    _mark_failed(shipment, last_error)
    raise ShipmentUnavailable("No shipping provider could create the shipment.")


def _mark_failed(shipment, failure_code):
    with transaction.atomic():
        locked = Shipment.objects.select_for_update().get(pk=shipment.pk)
        if locked.status not in {Shipment.Status.CREATING, Shipment.Status.FAILED}:
            return locked
        locked.status = Shipment.Status.FAILED
        locked.failure_code = failure_code[:64]
        locked.save(update_fields=("status", "failure_code", "updated_at"))
        return locked


def create_shipment(*, seller, seller_order_id, idempotency_key):
    existing = Shipment.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.seller_order.seller_id != seller.id:
            raise ShipmentOwnershipError(
                "The idempotency key belongs to another seller."
            )
        if existing.seller_order_id != seller_order_id:
            raise ShipmentConflict(
                "The idempotency key was used for another seller order."
            )
        return existing, False
    try:
        with transaction.atomic():
            try:
                seller_order = (
                    SellerOrder.objects.select_for_update(**row_lock_options())
                    .select_related("order", "shipping_quote__provider")
                    .get(pk=seller_order_id, seller=seller)
                )
            except SellerOrder.DoesNotExist as error:
                raise ShipmentOwnershipError(
                    "Use a seller order owned by this seller."
                ) from error
            if seller_order.status != OrderStatus.PACKED:
                raise ShipmentConflict("Pack the seller order before shipment.")
            existing_for_order = (
                Shipment.objects.filter(seller_order=seller_order)
                .exclude(status=Shipment.Status.CANCELLED)
                .first()
            )
            if existing_for_order:
                if existing_for_order.status != Shipment.Status.FAILED:
                    return existing_for_order, False
                # Seller retry after every carrier failed. A carrier booking that
                # may already exist is resumed with the same carrier only (see
                # _create_with_fallback), so a retry cannot double-dispatch.
                retry = Shipment.objects.select_for_update().get(
                    pk=existing_for_order.pk
                )
                if retry.status != Shipment.Status.FAILED:
                    return retry, False
                retry.status = Shipment.Status.CREATING
                retry.failure_code = ""
                retry.save(update_fields=("status", "failure_code", "updated_at"))
                shipment = retry
            else:
                shipment = None
            if shipment is None:
                shipment = Shipment.objects.create(
                    seller_order=seller_order,
                    idempotency_key=idempotency_key,
                    delivery_verification_required=business_settings().delivery_verification_required,
                )
    except IntegrityError:
        existing = Shipment.objects.filter(seller_order_id=seller_order_id).first()
        if existing and existing.seller_order.seller_id == seller.id:
            return existing, False
        raise
    return _create_with_fallback(shipment)


def apply_tracking_event(
    *,
    shipment_id,
    status,
    occurred_at,
    provider_event_id="",
    location="",
    description="",
    payload_digest="",
):
    normalized_status = _normalize_status(status)
    if timezone.is_naive(occurred_at):
        occurred_at = timezone.make_aware(
            occurred_at,
            timezone.get_current_timezone(),
        )
    with transaction.atomic():
        shipment = (
            Shipment.objects.select_for_update(**row_lock_options())
            .select_related("seller_order__order")
            .get(pk=shipment_id)
        )
        if provider_event_id:
            existing = ShipmentTrackingEvent.objects.filter(
                shipment=shipment,
                provider_event_id=provider_event_id,
            ).first()
            if existing:
                return shipment, existing, False
        if (
            normalized_status == Shipment.Status.DELIVERED
            and shipment.delivery_verification_required
            and not shipment.delivery_verified_at
        ):
            normalized_status = Shipment.Status.OUT_FOR_DELIVERY
            description = (
                "Carrier reported delivery; awaiting customer delivery verification."
            )
        event = ShipmentTrackingEvent.objects.create(
            shipment=shipment,
            provider_event_id=provider_event_id,
            status=normalized_status,
            occurred_at=occurred_at,
            location=location,
            description=description,
            payload_digest=payload_digest,
        )
        current_rank = STATUS_ORDER.get(shipment.status, -1)
        incoming_rank = STATUS_ORDER.get(normalized_status, -1)
        terminal_override = normalized_status in {
            Shipment.Status.CANCELLED,
            Shipment.Status.DELIVERY_FAILED,
        }
        newer_event = (
            shipment.last_tracking_event_at is None
            or occurred_at >= shipment.last_tracking_event_at
        )
        current_terminal = shipment.status in {
            Shipment.Status.DELIVERED,
            Shipment.Status.CANCELLED,
        }
        if (
            newer_event
            and not current_terminal
            and (incoming_rank >= current_rank or terminal_override)
        ):
            shipment.status = normalized_status
            shipment.last_tracking_sync_at = timezone.now()
            shipment.last_tracking_event_at = occurred_at
            fields = [
                "status",
                "last_tracking_sync_at",
                "last_tracking_event_at",
                "updated_at",
            ]
            if normalized_status == Shipment.Status.DELIVERED:
                shipment.delivered_at = occurred_at
                fields.append("delivered_at")
            if normalized_status == Shipment.Status.CANCELLED:
                shipment.cancelled_at = occurred_at
                fields.append("cancelled_at")
            shipment.save(update_fields=fields)
            order_status = ORDER_STATUS_BY_SHIPMENT.get(normalized_status)
            if order_status:
                _set_seller_order_status(
                    shipment.seller_order,
                    order_status,
                    f"Shipment tracking updated: {description or normalized_status}.",
                )
        return shipment, event, True


def refresh_tracking(*, shipment):
    if not shipment.provider_id or not shipment.provider_shipment_id:
        raise ShipmentConflict("Shipment has no provider reference.")
    started = time.monotonic()
    try:
        provider = bind_account(
            shipment.provider, shipment.seller_order.seller_id, shipment.account
        )
        result = registry.get(provider.adapter_code).track_shipment(
            provider,
            shipment,
        )
        updated, event, created = apply_tracking_event(
            shipment_id=shipment.id,
            status=result.status,
            occurred_at=result.occurred_at,
            provider_event_id=result.provider_event_id,
            location=result.location,
            description=result.description,
        )
    except Exception as error:
        ShippingProviderAttempt.objects.create(
            request_id=uuid.uuid4(),
            provider=shipment.provider,
            warehouse=shipment.seller_order.warehouse,
            seller=shipment.seller_order.seller,
            shipment=shipment,
            kind=ShippingProviderAttempt.Kind.TRACKING,
            outcome=ShippingProviderAttempt.Outcome.ERROR,
            safe_error_code=getattr(error, "code", "provider_error"),
            selection_reason="tracking_refresh",
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise ShipmentUnavailable("Provider tracking is unavailable.") from error
    ShippingProviderAttempt.objects.create(
        request_id=uuid.uuid4(),
        provider=shipment.provider,
        warehouse=shipment.seller_order.warehouse,
        seller=shipment.seller_order.seller,
        shipment=shipment,
        kind=ShippingProviderAttempt.Kind.TRACKING,
        outcome=ShippingProviderAttempt.Outcome.TRACKED,
        selection_reason="tracking_refresh",
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return updated, event, created


def cancel_shipment(*, shipment, actor):
    if shipment.status == Shipment.Status.CANCELLED:
        return shipment, False
    if shipment.status not in {
        Shipment.Status.CREATED,
        Shipment.Status.LABEL_READY,
    }:
        raise ShipmentConflict("Only a pre-pickup shipment can be cancelled.")
    started = time.monotonic()
    try:
        provider = bind_account(
            shipment.provider, shipment.seller_order.seller_id, shipment.account
        )
        result = registry.get(provider.adapter_code).cancel_shipment(
            provider,
            shipment,
        )
        if _normalize_status(result.status) != Shipment.Status.CANCELLED:
            raise ShipmentConflict("Provider did not confirm cancellation.")
    except Exception as error:
        ShippingProviderAttempt.objects.create(
            request_id=uuid.uuid4(),
            provider=shipment.provider,
            warehouse=shipment.seller_order.warehouse,
            seller=shipment.seller_order.seller,
            shipment=shipment,
            kind=ShippingProviderAttempt.Kind.SHIPMENT_CANCEL,
            outcome=ShippingProviderAttempt.Outcome.ERROR,
            safe_error_code=getattr(error, "code", "provider_error"),
            selection_reason="shipment_cancellation",
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise ShipmentUnavailable("Provider could not cancel shipment.") from error
    updated, _, _ = apply_tracking_event(
        shipment_id=shipment.id,
        status=Shipment.Status.CANCELLED,
        occurred_at=timezone.now(),
        provider_event_id=f"shipment-cancelled-{shipment.id}",
        description=f"Shipment cancelled by {actor.email}.",
    )
    with transaction.atomic():
        seller_order = (
            SellerOrder.objects.select_for_update(**row_lock_options())
            .select_related("order")
            .get(pk=updated.seller_order_id)
        )
        _set_seller_order_status(
            seller_order,
            OrderStatus.PACKED,
            "Carrier shipment cancelled; order remains packed for re-shipment.",
            actor=actor,
        )
    ShippingProviderAttempt.objects.create(
        request_id=uuid.uuid4(),
        provider=shipment.provider,
        warehouse=shipment.seller_order.warehouse,
        seller=shipment.seller_order.seller,
        shipment=shipment,
        kind=ShippingProviderAttempt.Kind.SHIPMENT_CANCEL,
        outcome=ShippingProviderAttempt.Outcome.CANCELLED,
        selection_reason="shipment_cancellation",
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return updated, True


def reselect_shipment(*, shipment_id, provider, reason):
    with transaction.atomic():
        shipment = Shipment.objects.select_for_update().get(pk=shipment_id)
        booking = shipment.provider_snapshot.get("native_booking", {})
        if booking and booking.get("provider") != str(provider.pk):
            raise ShipmentConflict(
                "Reconcile the existing carrier booking before "
                "selecting another provider."
            )
        if shipment.status != Shipment.Status.FAILED:
            raise ShipmentConflict(
                "Provider override is allowed only after creation failure."
            )
        shipment.status = Shipment.Status.CREATING
        shipment.failure_code = ""
        shipment.save(update_fields=("status", "failure_code", "updated_at"))
    return _create_with_fallback(
        shipment,
        preferred_provider=provider,
        override_reason=reason,
    )


def payload_digest(raw_body):
    return hashlib.sha256(raw_body).hexdigest()
