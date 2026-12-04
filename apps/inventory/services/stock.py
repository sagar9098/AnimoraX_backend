import time
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, OperationalError, transaction
from django.utils import timezone

from ..models import (
    Inventory,
    InventoryReservation,
    InventoryTransaction,
)

from apps.common.db_locks import row_lock_options
QUANTITY_STEP = Decimal("0.001")
BALANCE_FIELDS = (
    "on_hand_quantity",
    "reserved_quantity",
    "damaged_quantity",
    "returned_quantity",
    "in_transit_quantity",
)


class InventoryError(Exception):
    pass


class InventoryOwnershipError(InventoryError):
    pass


class InventoryConflict(InventoryError):
    pass


class InsufficientStock(InventoryError):
    pass


class InvalidInventoryOperation(InventoryError):
    pass


def _quantity(value):
    try:
        return Decimal(value).quantize(QUANTITY_STEP)
    except (InvalidOperation, TypeError, ValueError) as error:
        raise InvalidInventoryOperation("Quantity must be a valid decimal.") from error


def _assert_ownership(*, warehouse, variant, actor, allow_admin=False):
    if actor is None or warehouse.seller_id != variant.product.seller_id:
        raise InventoryOwnershipError(
            "The warehouse and product variant must belong to the same seller."
        )
    if allow_admin and actor.is_active and (
        actor.is_superuser or actor.groups.filter(name="admin").exists()
    ):
        return
    if (
        warehouse.seller_id != actor.id
        or variant.product.seller_id != actor.id
    ):
        raise InventoryOwnershipError(
            "The warehouse and product variant must belong to the acting seller."
        )


def _locked_inventory(*, warehouse, variant):
    try:
        return Inventory.objects.select_for_update().get(
            warehouse=warehouse,
            variant=variant,
        )
    except Inventory.DoesNotExist:
        try:
            with transaction.atomic():
                return Inventory.objects.create(
                    warehouse=warehouse,
                    variant=variant,
                )
        except IntegrityError:
            return Inventory.objects.select_for_update().get(
                warehouse=warehouse,
                variant=variant,
            )


def _validate_balances(inventory):
    for field_name in BALANCE_FIELDS:
        if getattr(inventory, field_name) < 0:
            label = field_name.replace("_", " ").capitalize()
            raise InvalidInventoryOperation(f"{label} cannot be negative.")
    if (
        not inventory.allow_backorder
        and inventory.reserved_quantity > inventory.on_hand_quantity
    ):
        raise InsufficientStock("Reserved quantity cannot exceed on-hand stock.")


def _record_transaction(
    *,
    inventory,
    actor,
    transaction_type,
    deltas,
    reservation=None,
    reference="",
    note="",
    idempotency_key=None,
):
    return InventoryTransaction.objects.create(
        inventory=inventory,
        reservation=reservation,
        actor=actor,
        transaction_type=transaction_type,
        on_hand_delta=deltas.get("on_hand_quantity", Decimal("0")),
        reserved_delta=deltas.get("reserved_quantity", Decimal("0")),
        damaged_delta=deltas.get("damaged_quantity", Decimal("0")),
        returned_delta=deltas.get("returned_quantity", Decimal("0")),
        in_transit_delta=deltas.get("in_transit_quantity", Decimal("0")),
        on_hand_after=inventory.on_hand_quantity,
        reserved_after=inventory.reserved_quantity,
        damaged_after=inventory.damaged_quantity,
        returned_after=inventory.returned_quantity,
        in_transit_after=inventory.in_transit_quantity,
        reference=reference,
        note=note,
        idempotency_key=idempotency_key,
    )


def _retry_locked(operation):
    for attempt in range(4):
        try:
            return operation()
        except OperationalError as error:
            if "locked" not in str(error).lower() or attempt == 3:
                raise
            time.sleep(0.02 * (attempt + 1))
    raise RuntimeError("Unreachable inventory retry state.")


def adjust_inventory(
    *,
    warehouse,
    variant,
    actor,
    deltas,
    low_stock_threshold=None,
    allow_backorder=None,
    reference="",
    note="",
    idempotency_key=None,
    allow_admin=False,
):
    _assert_ownership(
        warehouse=warehouse, variant=variant, actor=actor, allow_admin=allow_admin
    )
    normalized = {
        field_name: _quantity(deltas.get(field_name, 0))
        for field_name in BALANCE_FIELDS
    }
    if not any(normalized.values()) and low_stock_threshold is None:
        if allow_backorder is None:
            raise InvalidInventoryOperation(
                "Supply at least one balance, threshold, or backorder change."
            )

    def operation():
        with transaction.atomic():
            if idempotency_key:
                existing = (
                    InventoryTransaction.objects.select_related("inventory")
                    .filter(idempotency_key=idempotency_key)
                    .first()
                )
                if existing:
                    if (
                        existing.inventory.warehouse_id != warehouse.id
                        or existing.inventory.variant_id != variant.id
                        or existing.transaction_type
                        != InventoryTransaction.Type.ADJUSTMENT
                    ):
                        raise InventoryConflict(
                            "The idempotency key was used for another operation."
                        )
                    return existing.inventory, existing

            inventory = _locked_inventory(
                warehouse=warehouse,
                variant=variant,
            )
            for field_name, delta in normalized.items():
                setattr(
                    inventory,
                    field_name,
                    getattr(inventory, field_name) + delta,
                )
            if low_stock_threshold is not None:
                threshold = _quantity(low_stock_threshold)
                if threshold < 0:
                    raise InvalidInventoryOperation(
                        "Low-stock threshold cannot be negative."
                    )
                inventory.low_stock_threshold = threshold
            if allow_backorder is not None:
                inventory.allow_backorder = allow_backorder
            _validate_balances(inventory)
            inventory.save()
            event = _record_transaction(
                inventory=inventory,
                actor=actor,
                transaction_type=InventoryTransaction.Type.ADJUSTMENT,
                deltas=normalized,
                reference=reference,
                note=note,
                idempotency_key=idempotency_key,
            )
            return inventory, event

    return _retry_locked(operation)


def reserve_inventory(
    *,
    inventory,
    quantity,
    actor,
    idempotency_key,
    reference_type="",
    reference_id="",
    expires_at=None,
    enforce_seller_ownership=True,
):
    requested = _quantity(quantity)
    if requested <= 0:
        raise InvalidInventoryOperation("Reservation quantity must be positive.")
    if enforce_seller_ownership:
        _assert_ownership(
            warehouse=inventory.warehouse,
            variant=inventory.variant,
            actor=actor,
        )

    def operation():
        with transaction.atomic():
            existing = (
                InventoryReservation.objects.select_related(
                    "inventory__warehouse",
                    "inventory__variant__product",
                )
                .filter(idempotency_key=idempotency_key)
                .first()
            )
            if existing:
                if (
                    existing.inventory_id != inventory.id
                    or existing.quantity != requested
                ):
                    raise InventoryConflict(
                        "The idempotency key was used for another reservation."
                    )
                return existing

            locked = (
                Inventory.objects.select_for_update(**row_lock_options())
                .select_related("warehouse", "variant__product")
                .get(pk=inventory.pk)
            )
            if not locked.allow_backorder and locked.available_quantity < requested:
                raise InsufficientStock("Insufficient available stock.")
            locked.reserved_quantity += requested
            _validate_balances(locked)
            locked.save(update_fields=("reserved_quantity", "updated_at"))
            reservation = InventoryReservation.objects.create(
                inventory=locked,
                quantity=requested,
                reference_type=reference_type,
                reference_id=reference_id,
                idempotency_key=idempotency_key,
                expires_at=expires_at,
            )
            _record_transaction(
                inventory=locked,
                reservation=reservation,
                actor=actor,
                transaction_type=InventoryTransaction.Type.RESERVATION,
                deltas={"reserved_quantity": requested},
                reference=f"{reference_type}:{reference_id}".strip(":"),
                idempotency_key=f"reserve-{reservation.id}",
            )
            return reservation

    return _retry_locked(operation)


def reserve_inventory_for_checkout(
    *,
    inventory,
    quantity,
    customer,
    idempotency_key,
    reference_id,
    expires_at,
):
    return reserve_inventory(
        inventory=inventory,
        quantity=quantity,
        actor=customer,
        idempotency_key=idempotency_key,
        reference_type="order",
        reference_id=reference_id,
        expires_at=expires_at,
        enforce_seller_ownership=False,
    )


def _finish_reservation(
    *,
    reservation,
    actor,
    target_status,
    allow_order_system_release=False,
):
    def operation():
        with transaction.atomic():
            locked_reservation = (
                InventoryReservation.objects.select_for_update(**row_lock_options())
                .select_related("inventory__warehouse", "inventory__variant__product")
                .get(pk=reservation.pk)
            )
            if actor is None:
                system_order_release = (
                    allow_order_system_release
                    and target_status == InventoryReservation.Status.RELEASED
                    and locked_reservation.reference_type == "order"
                )
                if (
                    target_status != InventoryReservation.Status.EXPIRED
                    and not system_order_release
                ):
                    raise InventoryOwnershipError(
                        "Only automatic expiry may run without an actor."
                    )
            else:
                _assert_ownership(
                    warehouse=locked_reservation.inventory.warehouse,
                    variant=locked_reservation.inventory.variant,
                    actor=actor,
                )
            if locked_reservation.status == target_status:
                return locked_reservation
            if locked_reservation.status != InventoryReservation.Status.ACTIVE:
                raise InventoryConflict("Only an active reservation can change state.")
            locked_inventory = Inventory.objects.select_for_update().get(
                pk=locked_reservation.inventory_id
            )
            quantity = locked_reservation.quantity
            if locked_inventory.reserved_quantity < quantity:
                raise InventoryConflict(
                    "Reserved balance is lower than the reservation quantity."
                )

            locked_inventory.reserved_quantity -= quantity
            deltas = {"reserved_quantity": -quantity}
            now = timezone.now()
            if target_status == InventoryReservation.Status.CONSUMED:
                if locked_inventory.on_hand_quantity < quantity:
                    raise InsufficientStock(
                        "On-hand stock is lower than the reservation quantity."
                    )
                locked_inventory.on_hand_quantity -= quantity
                deltas["on_hand_quantity"] = -quantity
                locked_reservation.consumed_at = now
                transaction_type = InventoryTransaction.Type.CONSUMPTION
                timestamp_field = "consumed_at"
            else:
                locked_reservation.released_at = now
                transaction_type = InventoryTransaction.Type.RELEASE
                timestamp_field = "released_at"

            locked_reservation.status = target_status
            _validate_balances(locked_inventory)
            locked_inventory.save(
                update_fields=(
                    "on_hand_quantity",
                    "reserved_quantity",
                    "updated_at",
                )
            )
            locked_reservation.save(update_fields=("status", timestamp_field))
            _record_transaction(
                inventory=locked_inventory,
                reservation=locked_reservation,
                actor=actor,
                transaction_type=transaction_type,
                deltas=deltas,
                reference=(
                    f"{locked_reservation.reference_type}:"
                    f"{locked_reservation.reference_id}"
                ).strip(":"),
                idempotency_key=f"{target_status}-{locked_reservation.id}",
            )
            return locked_reservation

    return _retry_locked(operation)


def release_reservation(*, reservation, actor):
    return _finish_reservation(
        reservation=reservation,
        actor=actor,
        target_status=InventoryReservation.Status.RELEASED,
    )


def release_order_reservation(*, reservation):
    return _finish_reservation(
        reservation=reservation,
        actor=None,
        target_status=InventoryReservation.Status.RELEASED,
        allow_order_system_release=True,
    )


def consume_reservation(*, reservation, actor):
    return _finish_reservation(
        reservation=reservation,
        actor=actor,
        target_status=InventoryReservation.Status.CONSUMED,
    )


def expire_reservation(*, reservation):
    return _finish_reservation(
        reservation=reservation,
        actor=None,
        target_status=InventoryReservation.Status.EXPIRED,
    )
