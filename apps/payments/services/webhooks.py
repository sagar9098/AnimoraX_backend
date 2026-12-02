import hashlib
import json
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import Payment, PaymentProvider, PaymentWebhookEvent, Refund
from ..providers.base import PaymentProviderError
from ..providers.helpers import currency_major_amount, major_amount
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


def process_webhook(
    *,
    provider_code,
    raw_body,
    signature,
    event_id="",
    headers=None,
):
    try:
        provider = PaymentProvider.objects.get(
            code=provider_code,
            is_active=True,
        )
    except PaymentProvider.DoesNotExist as error:
        raise WebhookError("Payment provider is unavailable.") from error
    try:
        adapter = registry.get(provider.adapter_code)
        adapter.verify_webhook(provider, raw_body, signature, headers=headers)
    except (LookupError, PaymentProviderError) as error:
        raise WebhookSignatureError("Webhook signature verification failed.") from error
    except Exception as error:
        raise WebhookSignatureError("Webhook signature verification failed.") from error
    try:
        payload = (
            adapter.decode_webhook(raw_body)
            if hasattr(adapter, "decode_webhook")
            else json.loads(raw_body.decode("utf-8"))
        )
        normalized = (
            adapter.verified_webhook(provider, payload)
            if hasattr(adapter, "verified_webhook")
            else adapter.normalize_webhook(payload)
        )
        event_type = normalized["event_type"]
    except (
        UnicodeDecodeError,
        ValueError,
        KeyError,
        TypeError,
        PaymentProviderError,
    ) as error:
        raise WebhookError("Webhook body is invalid.") from error
    digest = hashlib.sha256(raw_body).hexdigest()
    event_id = event_id or payload.get("id") or digest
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
            payment = Payment.objects.filter(
                provider=provider,
                provider_order_id=normalized["provider_order_id"],
            ).first()
            event.provider_payment_id = normalized["provider_payment_id"]
            amount = (
                Decimal(str(normalized["amount"]))
                if normalized.get("major_amount")
                else currency_major_amount(
                    normalized["amount"],
                    normalized["currency"],
                )
                if provider.adapter_code == PaymentProvider.Adapter.STRIPE
                else major_amount(normalized["amount"])
            )
            if payment is None:
                from rest_framework.exceptions import ValidationError

                from apps.marketplace.funding import capture_topup
                from apps.marketplace.models import WalletTopUp

                topup = WalletTopUp.objects.filter(
                    provider=provider, provider_order_id=normalized["provider_order_id"]
                ).first()
                if not topup or normalized["status"] != "captured":
                    raise PaymentConflict(
                        "No matching payment or wallet funding request."
                    )
                try:
                    capture_topup(
                        topup_id=topup.id,
                        amount=amount,
                        currency=normalized["currency"],
                        provider_payment_id=normalized["provider_payment_id"],
                    )
                except ValidationError as error:
                    raise PaymentConflict(
                        "Wallet funding verification failed."
                    ) from error
            else:
                capture_from_webhook(
                    payment=payment,
                    provider_payment_id=normalized["provider_payment_id"],
                    amount=amount,
                    currency=normalized["currency"],
                    status=normalized["status"],
                    event_id=event_id,
                )
            event.save(update_fields=("provider_payment_id",))
            _finish_event(event, PaymentWebhookEvent.Status.PROCESSED)
        elif event_type == "payment.failed":
            payment = Payment.objects.get(
                provider=provider,
                provider_order_id=normalized["provider_order_id"],
            )
            event.provider_payment_id = normalized.get("provider_payment_id", "")
            event.save(update_fields=("provider_payment_id",))
            fail_payment(
                payment_id=payment.id,
                error_code="provider_payment_failed",
                source_key=f"webhook-{event_id}",
            )
            _finish_event(event, PaymentWebhookEvent.Status.PROCESSED)
        elif event_type == "refund.processed":
            refund = Refund.objects.get(
                payment__provider=provider,
                provider_refund_id=normalized["provider_refund_id"],
            )
            amount = (
                Decimal(str(normalized["amount"]))
                if normalized.get("major_amount")
                else currency_major_amount(
                    normalized["amount"],
                    normalized["currency"],
                )
                if provider.adapter_code == PaymentProvider.Adapter.STRIPE
                else major_amount(normalized["amount"])
            )
            if (
                amount != refund.amount - refund.wallet_amount
                or normalized["currency"].upper() != refund.currency.upper()
            ):
                raise PaymentConflict("Webhook refund amount does not match.")
            event.provider_refund_id = normalized["provider_refund_id"]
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
