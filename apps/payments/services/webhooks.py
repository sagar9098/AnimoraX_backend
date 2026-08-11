import hashlib
import json

from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import Payment, PaymentProvider, PaymentWebhookEvent, Refund
from ..providers.base import PaymentProviderError
from ..providers.helpers import major_amount
from ..providers.registry import registry
from .processor import (
    PaymentConflict,
    capture_from_webhook,
    complete_refund,
    fail_payment,
)


class WebhookError(Exception):
    pass


class WebhookSignatureError(WebhookError):
    pass


def _entity(payload, name):
    try:
        value = payload["payload"][name]["entity"]
    except (KeyError, TypeError) as error:
        raise WebhookError("Webhook payload is missing its entity.") from error
    if not isinstance(value, dict):
        raise WebhookError("Webhook entity is invalid.")
    return value


def _finish_event(event, status, error_code=""):
    event.status = status
    event.error_code = error_code
    event.processed_at = timezone.now()
    event.save(update_fields=("status", "error_code", "processed_at"))


def process_webhook(*, provider_code, raw_body, signature, event_id=""):
    try:
        provider = PaymentProvider.objects.get(
            code=provider_code,
            is_active=True,
        )
    except PaymentProvider.DoesNotExist as error:
        raise WebhookError("Payment provider is unavailable.") from error
    try:
        adapter = registry.get(provider.adapter_code)
        adapter.verify_webhook(provider, raw_body, signature)
    except (LookupError, PaymentProviderError) as error:
        raise WebhookSignatureError("Webhook signature verification failed.") from error
    except Exception as error:
        raise WebhookSignatureError("Webhook signature verification failed.") from error
    try:
        payload = json.loads(raw_body.decode("utf-8"))
        event_type = payload["event"]
    except (UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
        raise WebhookError("Webhook body is invalid.") from error
    digest = hashlib.sha256(raw_body).hexdigest()
    event_id = event_id or digest
    try:
        with transaction.atomic():
            event, created = PaymentWebhookEvent.objects.get_or_create(
                provider=provider,
                event_id=event_id,
                defaults={
                    "event_type": event_type,
                    "payload_digest": digest,
                    "signature_verified": True,
                },
            )
    except IntegrityError:
        event = PaymentWebhookEvent.objects.get(
            provider=provider,
            event_id=event_id,
        )
        created = False
    if not created:
        return event, False

    try:
        if event_type == "payment.captured":
            entity = _entity(payload, "payment")
            payment = Payment.objects.get(
                provider=provider,
                provider_order_id=entity["order_id"],
            )
            event.provider_payment_id = entity["id"]
            capture_from_webhook(
                payment=payment,
                provider_payment_id=entity["id"],
                amount=major_amount(entity["amount"]),
                currency=entity["currency"],
                status=entity["status"],
                event_id=event_id,
            )
            event.save(update_fields=("provider_payment_id",))
            _finish_event(event, PaymentWebhookEvent.Status.PROCESSED)
        elif event_type == "payment.failed":
            entity = _entity(payload, "payment")
            payment = Payment.objects.get(
                provider=provider,
                provider_order_id=entity["order_id"],
            )
            event.provider_payment_id = entity.get("id", "")
            event.save(update_fields=("provider_payment_id",))
            fail_payment(
                payment_id=payment.id,
                error_code="provider_payment_failed",
                source_key=f"webhook-{event_id}",
            )
            _finish_event(event, PaymentWebhookEvent.Status.PROCESSED)
        elif event_type == "refund.processed":
            entity = _entity(payload, "refund")
            refund = Refund.objects.get(
                payment__provider=provider,
                provider_refund_id=entity["id"],
            )
            if (
                major_amount(entity["amount"]) != refund.amount
                or entity["currency"].upper() != refund.currency.upper()
            ):
                raise PaymentConflict("Webhook refund amount does not match.")
            event.provider_refund_id = entity["id"]
            event.save(update_fields=("provider_refund_id",))
            complete_refund(
                refund_id=refund.id,
                source_key=f"webhook-{event_id}",
            )
            _finish_event(event, PaymentWebhookEvent.Status.PROCESSED)
        else:
            _finish_event(event, PaymentWebhookEvent.Status.IGNORED)
    except (
        KeyError,
        Payment.DoesNotExist,
        Refund.DoesNotExist,
        PaymentConflict,
        WebhookError,
    ) as error:
        _finish_event(
            event,
            PaymentWebhookEvent.Status.FAILED,
            "event_processing_failed",
        )
        raise WebhookError("Webhook event could not be processed.") from error
    return event, True
