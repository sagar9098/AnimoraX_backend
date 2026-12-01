import hashlib
import hmac
import time

from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import (
    checkout_url,
    currency_major_amount,
    currency_minor_amount,
    environment_secret,
)
from .hosted import JsonHostedAdapter, hosted_url, path_id, payment_reference


class PaystackPaymentAdapter(JsonHostedAdapter):
    default_base_url = "https://api.paystack.co"

    def create_order(self, provider, payment):
        reference = payment_reference(payment)
        data = self._data(
            provider,
            "POST",
            "transaction/initialize",
            {
                "reference": reference,
                "email": self.customer_email(payment),
                "amount": currency_minor_amount(payment.amount, payment.currency),
                "currency": payment.currency,
                "callback_url": checkout_url(provider, payment),
            },
        )
        if data.get("reference") != reference:
            raise PaymentProviderError("payment_reference_mismatch")
        return PaymentOrderResult(
            reference,
            payment.amount,
            payment.currency,
            checkout_url=hosted_url(data.get("authorization_url")),
        )

    def _verified(self, provider, reference):
        data = self._data(provider, "GET", f"transaction/verify/{path_id(reference)}")
        if data.get("reference") != reference or data.get("status") != "success":
            raise PaymentProviderError("payment_not_captured")
        try:
            return PaymentVerificationResult(
                reference,
                str(data["id"]),
                currency_major_amount(data["amount"], data["currency"]),
                data["currency"],
                "captured",
            )
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        if provider_payment_id != payment.provider_order_id:
            raise PaymentProviderError("payment_reference_mismatch")
        return self._verified(provider, payment.provider_order_id)

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        modern = headers.get("paystack-signature", "")
        if modern:
            parts = {}
            for part in modern.split(","):
                key, _, value = part.strip().partition("=")
                parts.setdefault(key, []).append(value)
            try:
                timestamp = parts["t"][0]
                if abs(time.time() - int(timestamp)) > 300:
                    raise ValueError
                secret = environment_secret(
                    provider.webhook_secret_env_var, "webhook_secret_unavailable"
                )
                expected = hmac.new(
                    secret.encode(),
                    timestamp.encode() + b"." + raw_body,
                    hashlib.sha512,
                ).hexdigest()
                if not any(
                    hmac.compare_digest(expected, v.partition(":")[2])
                    for v in parts.get("v1", [])
                ):
                    raise ValueError
            except (KeyError, ValueError) as error:
                raise PaymentProviderError("invalid_signature") from error
        else:
            secret = environment_secret(
                provider.key_secret_env_var, "credentials_unavailable"
            )
            expected = hmac.new(secret.encode(), raw_body, hashlib.sha512).hexdigest()
            if not hmac.compare_digest(
                expected, headers.get("x-paystack-signature", signature or "")
            ):
                raise PaymentProviderError("invalid_signature")
        return True

    def create_refund(self, provider, payment, refund):
        data = self._data(
            provider,
            "POST",
            "refund",
            {
                "transaction": payment.provider_order_id,
                "amount": currency_minor_amount(refund.amount, refund.currency),
                "currency": refund.currency,
                "reference": str(refund.id),
            },
        )
        try:
            if data["status"] in {"failed", "rejected"}:
                raise PaymentProviderError("refund_failed")
            return RefundResult(
                str(data["id"]),
                currency_major_amount(data["amount"], data["currency"]),
                data["currency"],
                "processed" if data["status"] == "processed" else "pending",
            )
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verified_webhook(self, provider, payload):
        event = payload.get("event", "unknown")
        try:
            if event == "charge.success":
                verified = self._verified(provider, payload["data"]["reference"])
                return {
                    "event_type": "payment.captured",
                    "provider_order_id": verified.provider_order_id,
                    "provider_payment_id": verified.provider_payment_id,
                    "amount": str(verified.amount),
                    "currency": verified.currency,
                    "status": "captured",
                    "major_amount": True,
                }
            if event == "refund.processed":
                data = payload["data"]
                return {
                    "event_type": "refund.processed",
                    "provider_refund_id": str(data["id"]),
                    "amount": data["amount"],
                    "currency": data["currency"],
                    "status": "processed",
                }
            return {"event_type": event}
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error
