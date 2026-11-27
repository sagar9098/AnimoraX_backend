import hashlib
import hmac
import json
import os

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.shipping.models import (
    Shipment,
    ShippingProvider,
    ShippingWebhookEvent,
)

from .accounts import bind_account
from .shipments import ShipmentConflict, apply_tracking_event


class ShippingWebhookError(Exception):
    pass


class ShippingWebhookSignatureError(ShippingWebhookError):
    pass


def _verify_signature(provider, raw_body, signature):
    secret = os.getenv(provider.webhook_secret_env_var, "")
    if not provider.webhook_secret_env_var or not secret:
        raise ShippingWebhookSignatureError("Shipping webhook secret is unavailable.")
    expected = hmac.new(
        secret.encode(),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature or ""):
        raise ShippingWebhookSignatureError(
            "Shipping webhook signature verification failed."
        )


def _finish(event, status, error_code=""):
    event.status = status
    event.error_code = error_code
    event.processed_at = timezone.now()
    event.save(update_fields=("status", "error_code", "processed_at"))


def process_shipping_webhook(
    *,
    provider_code,
    raw_body,
    signature,
    event_id="",
):
    try:
        provider = ShippingProvider.objects.get(
            code=provider_code,
            is_active=True,
        )
    except ShippingProvider.DoesNotExist as error:
        raise ShippingWebhookError("Shipping provider is unavailable.") from error
    digest = hashlib.sha256(raw_body).hexdigest()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
        event_type = str(payload["event"])
        entity = payload["shipment"]
        if not isinstance(entity, dict):
            raise ValueError("Invalid shipment")
    except (UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
        raise ShippingWebhookError("Shipping webhook body is invalid.") from error
    account = None
    reference = str(entity.get("provider_shipment_id", ""))
    tracking = str(entity.get("tracking_number", ""))
    matched = Shipment.objects.filter(provider=provider)
    matched = (
        matched.filter(provider_shipment_id=reference)
        if reference
        else matched.filter(tracking_number=tracking)
        if tracking
        else matched.none()
    )
    matched = matched.select_related("account", "seller_order").first()
    if matched and matched.account_id:
        provider = bind_account(
            provider, matched.seller_order.seller_id, matched.account
        )
        account = matched.account
    _verify_signature(provider, raw_body, signature)
    event_id = event_id or digest
    try:
        with transaction.atomic():
            event, created = ShippingWebhookEvent.objects.get_or_create(
                provider=provider,
                account=account,
                event_id=event_id,
                defaults={
                    "event_type": event_type,
                    "payload_digest": digest,
                    "signature_verified": True,
                    "provider_shipment_id": str(entity.get("provider_shipment_id", "")),
                },
            )
    except IntegrityError:
        event = ShippingWebhookEvent.objects.get(
            provider=provider,
            account=account,
            event_id=event_id,
        )
        created = False
    if not created:
        return event, False
    if event_type not in {"shipment.updated", "tracking.updated"}:
        _finish(event, ShippingWebhookEvent.Status.IGNORED)
        return event, True
    try:
        provider_shipment_id = str(entity.get("provider_shipment_id", ""))
        tracking_number = str(entity.get("tracking_number", ""))
        lookup = {"provider": provider}
        if provider_shipment_id:
            lookup["provider_shipment_id"] = provider_shipment_id
        elif tracking_number:
            lookup["tracking_number"] = tracking_number
        else:
            raise ShippingWebhookError("Shipment reference is missing.")
        shipment = Shipment.objects.get(**lookup)
        occurred_at = parse_datetime(str(entity.get("occurred_at", "")))
        occurred_at = occurred_at or timezone.now()
        if timezone.is_naive(occurred_at):
            occurred_at = timezone.make_aware(
                occurred_at,
                timezone.get_current_timezone(),
            )
        apply_tracking_event(
            shipment_id=shipment.id,
            status=entity["status"],
            occurred_at=occurred_at,
            provider_event_id=str(entity.get("event_id", event_id)),
            location=str(entity.get("location", "")),
            description=str(entity.get("description", "")),
            payload_digest=digest,
        )
        _finish(event, ShippingWebhookEvent.Status.PROCESSED)
    except (
        KeyError,
        Shipment.DoesNotExist,
        Shipment.MultipleObjectsReturned,
        ShipmentConflict,
        ShippingWebhookError,
    ) as error:
        _finish(
            event,
            ShippingWebhookEvent.Status.FAILED,
            "event_processing_failed",
        )
        raise ShippingWebhookError(
            "Shipping webhook event could not be processed."
        ) from error
    return event, True
