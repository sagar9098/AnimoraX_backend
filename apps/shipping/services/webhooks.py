import hashlib
import hmac
import json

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


def _verify_signature(provider, raw_body, signature, headers=None, path=None):
    if provider.adapter_code in {
        "dhl_express_native",
        "easyship_native",
        "australia_post_native",
        "delhivery_native",
        "sendcloud_native",
        "canada_post_native",
        "royal_mail_native",
        "usps_native",
    }:
        raise ShippingWebhookSignatureError(
            "This native adapter uses authenticated tracking polling; "
            "webhook ingestion is unavailable."
        )
    from ..credentials import webhook_secret

    try:
        secret = webhook_secret(provider)
    except Exception as error:
        raise ShippingWebhookSignatureError(
            "Shipping webhook credentials are unavailable."
        ) from error
    if not secret:
        raise ShippingWebhookSignatureError("Shipping webhook secret is unavailable.")
    if provider.adapter_code == "shiprocket_native":
        provided = (headers or {}).get("X-Api-Key", "")
        if not hmac.compare_digest(secret.encode(), str(provided).encode()):
            raise ShippingWebhookSignatureError("Carrier webhook token is invalid.")
        return
    if provider.adapter_code == "easypost_native":
        from apps.shipping.providers.base import ShippingProviderError
        from apps.shipping.providers.easypost import NativeEasyPostAdapter

        try:
            NativeEasyPostAdapter.verify_webhook(secret, raw_body, headers or {}, path)
        except ShippingProviderError as error:
            raise ShippingWebhookSignatureError(
                "Carrier webhook signature is invalid."
            ) from error
        return
    if provider.adapter_code == "shippo_native":
        from apps.shipping.providers.base import ShippingProviderError
        from apps.shipping.providers.shippo import NativeShippoAdapter

        try:
            NativeShippoAdapter.verify_webhook(secret, raw_body, headers or {})
        except ShippingProviderError as error:
            raise ShippingWebhookSignatureError(
                "Carrier webhook signature is invalid."
            ) from error
        return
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
    headers=None,
    path=None,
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
        if provider.adapter_code == "shiprocket_native":
            from apps.shipping.providers.base import ShippingProviderError
            from apps.shipping.providers.shiprocket import NativeShiprocketAdapter

            try:
                payload = NativeShiprocketAdapter.normalize_webhook(payload)
            except ShippingProviderError as error:
                raise ValueError from error
        elif provider.adapter_code == "easypost_native":
            from apps.shipping.providers.base import ShippingProviderError
            from apps.shipping.providers.easypost import NativeEasyPostAdapter

            try:
                payload = NativeEasyPostAdapter.normalize_webhook(payload)
            except ShippingProviderError as error:
                raise ValueError from error
        elif provider.adapter_code == "shippo_native":
            from apps.shipping.providers.base import ShippingProviderError
            from apps.shipping.providers.shippo import NativeShippoAdapter

            try:
                payload = NativeShippoAdapter.normalize_webhook(payload)
            except ShippingProviderError as error:
                raise ValueError from error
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
    _verify_signature(provider, raw_body, signature, headers, path)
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
    if not created and event.status != ShippingWebhookEvent.Status.FAILED:
        return event, False
    # A carrier retry of a previously failed event (for example one that arrived
    # before the shipment reference was stored) is processed again; tracking
    # events stay idempotent through their provider_event_id.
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
