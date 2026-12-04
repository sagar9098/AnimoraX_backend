"""One-use delivery codes. Only the purchasing customer can retrieve a code."""

import secrets
import uuid
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone

from apps.common.db_locks import row_lock_options
from apps.shipping.models import Shipment

from .shipments import ShipmentConflict, ShipmentOwnershipError, apply_tracking_event

CODE_LIFETIME = timedelta(minutes=10)
RESEND_DELAY = timedelta(seconds=60)
MAX_ATTEMPTS = 5


def issue_delivery_code(*, shipment_id, customer):
    with transaction.atomic():
        shipment = (
            Shipment.objects.select_for_update(**row_lock_options())
            .select_related("seller_order__order")
            .get(pk=shipment_id)
        )
        if shipment.seller_order.order.user_id != customer.id:
            raise ShipmentOwnershipError("This shipment belongs to another customer.")
        if not shipment.delivery_verification_required or shipment.delivery_verified_at:
            raise ShipmentConflict("This shipment does not need a delivery code.")
        if shipment.status != Shipment.Status.OUT_FOR_DELIVERY:
            raise ShipmentConflict(
                "Delivery codes are available when the shipment is out for delivery."
            )
        now = timezone.now()
        active = (
            shipment.delivery_code_expires_at
            and shipment.delivery_code_expires_at > now
        )
        if active and shipment.delivery_code_attempts >= MAX_ATTEMPTS:
            raise ShipmentConflict(
                "Too many attempts. Wait for the code to expire "
                "before requesting another."
            )
        if (
            shipment.delivery_code_issued_at
            and now - shipment.delivery_code_issued_at < RESEND_DELAY
        ):
            raise ShipmentConflict(
                "Wait 60 seconds before requesting another delivery code."
            )
        code = f"{secrets.randbelow(1_000_000):06d}"
        shipment.delivery_code_hash = make_password(code)
        shipment.delivery_code_expires_at = now + CODE_LIFETIME
        shipment.delivery_code_issued_at = now
        # A resend cannot reset the guessing limit within an active window.
        if not active:
            shipment.delivery_code_attempts = 0
        shipment.save(
            update_fields=(
                "delivery_code_hash",
                "delivery_code_expires_at",
                "delivery_code_issued_at",
                "delivery_code_attempts",
                "updated_at",
            )
        )
        return {"code": code, "expires_at": shipment.delivery_code_expires_at}


def verify_delivery_code(
    *, shipment_id, actor, code, is_admin=False, is_delivery_staff=False
):
    error = None
    with transaction.atomic():
        shipment = (
            Shipment.objects.select_for_update(**row_lock_options())
            .select_related("seller_order__order")
            .get(pk=shipment_id)
        )
        if is_delivery_staff:
            from apps.marketplace.models import DeliveryAssignment

            if (
                not actor.is_active
                or not actor.groups.filter(name="delivery_partner").exists()
                or not DeliveryAssignment.objects.filter(
                    shipment=shipment, staff=actor
                ).exists()
            ):
                raise ShipmentOwnershipError("This delivery is not assigned to you.")
        elif not is_admin and shipment.seller_order.seller_id != actor.id:
            raise ShipmentOwnershipError("This shipment belongs to another seller.")
        if not shipment.delivery_verification_required:
            raise ShipmentConflict(
                "Delivery verification is not enabled for this shipment."
            )
        if shipment.delivery_verified_at:
            return shipment
        if shipment.status != Shipment.Status.OUT_FOR_DELIVERY:
            raise ShipmentConflict("Only an out-for-delivery shipment can be verified.")
        now = timezone.now()
        if (
            not shipment.delivery_code_hash
            or not shipment.delivery_code_expires_at
            or shipment.delivery_code_expires_at <= now
        ):
            raise ShipmentConflict("Ask the customer to request a new delivery code.")
        if shipment.delivery_code_attempts >= MAX_ATTEMPTS:
            raise ShipmentConflict(
                "Too many attempts. Ask the customer to request a code "
                "after it expires."
            )
        shipment.delivery_code_attempts += 1
        if not check_password(code, shipment.delivery_code_hash):
            error = "Incorrect delivery code."
            shipment.save(update_fields=("delivery_code_attempts", "updated_at"))
        else:
            shipment.delivery_verified_at = now
            shipment.delivery_verified_by = actor
            shipment.delivery_code_hash = ""
            shipment.save(
                update_fields=(
                    "delivery_verified_at",
                    "delivery_verified_by",
                    "delivery_code_hash",
                    "delivery_code_attempts",
                    "updated_at",
                )
            )
            shipment, _, _ = apply_tracking_event(
                shipment_id=shipment.id,
                status=Shipment.Status.DELIVERED,
                occurred_at=max(
                    now,
                    (shipment.last_tracking_event_at or now)
                    + timedelta(microseconds=1),
                ),
                provider_event_id=f"delivery-verification-{uuid.uuid4()}",
                description="Delivery confirmed using the customer's one-time code.",
            )
    # Raise after commit so failed attempt counters cannot be rolled back.
    if error:
        raise ShipmentConflict(error)
    return shipment
