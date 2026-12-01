import hashlib
import hmac
import json
import time

from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import checkout_url, environment_secret
from .hosted import JsonHostedAdapter, amount, hosted_url, path_id, payment_reference


class MercadoPagoPaymentAdapter(JsonHostedAdapter):
    default_base_url = "https://api.mercadopago.com"

    def create_order(self, provider, payment):
        reference = payment_reference(payment)
        return_url = checkout_url(provider, payment)
        data = self._request(
            provider,
            "POST",
            "checkout/preferences",
            {
                "external_reference": reference,
                "items": [
                    {
                        "title": f"Order {payment.order.order_number}",
                        "quantity": 1,
                        "currency_id": payment.currency,
                        "unit_price": float(payment.amount),
                    }
                ],
                "payer": {"email": self.customer_email(payment)},
                "back_urls": {
                    "success": return_url,
                    "pending": return_url,
                    "failure": checkout_url(provider, payment, "cancel_url")
                    if provider.configuration.get("cancel_url")
                    else return_url,
                },
            },
            idempotency_key=reference,
        )
        url = (
            data.get("sandbox_init_point")
            if provider.configuration.get("sandbox")
            else data.get("init_point")
        )
        return PaymentOrderResult(
            reference, payment.amount, payment.currency, checkout_url=hosted_url(url)
        )

    @staticmethod
    def _verification(data):
        try:
            if data["status"] != "approved":
                raise PaymentProviderError("payment_not_captured")
            return PaymentVerificationResult(
                str(data["external_reference"]),
                str(data["id"]),
                amount(data["transaction_amount"]),
                data["currency_id"],
                "captured",
            )
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        if provider_payment_id != payment.provider_order_id:
            raise PaymentProviderError("payment_reference_mismatch")
        data = self._request(
            provider,
            "GET",
            f"v1/payments/search?external_reference={path_id(payment.provider_order_id)}&status=approved",
        )
        matches = [
            entry
            for entry in data.get("results", [])
            if str(entry.get("external_reference")) == payment.provider_order_id
            and entry.get("status") == "approved"
        ]
        if len(matches) != 1:
            raise PaymentProviderError("payment_not_captured")
        return self._verification(matches[0])

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        try:
            parts = dict(part.strip().split("=", 1) for part in signature.split(","))
            timestamp = parts["ts"]
            seconds = int(timestamp) / (1000 if len(timestamp) > 10 else 1)
            if abs(time.time() - seconds) > 300:
                raise ValueError
            data_id = str(json.loads(raw_body)["data"]["id"]).lower()
            if data_id != headers.get("x-mp-data-id", "").lower():
                raise ValueError
            request_id = headers["x-request-id"]
            manifest = f"id:{data_id};request-id:{request_id};ts:{timestamp};"
            secret = environment_secret(
                provider.webhook_secret_env_var, "webhook_secret_unavailable"
            )
            expected = hmac.new(
                secret.encode(), manifest.encode(), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(expected, parts["v1"]):
                raise ValueError
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_signature") from error
        return True

    def create_refund(self, provider, payment, refund):
        data = self._request(
            provider,
            "POST",
            f"v1/payments/{path_id(payment.provider_payment_id)}/refunds",
            {"amount": float(refund.amount)},
            idempotency_key=refund.idempotency_key,
        )
        try:
            if data["status"] != "approved":
                raise PaymentProviderError("refund_not_processed")
            return RefundResult(
                str(data["id"]), amount(data["amount"]), refund.currency, "processed"
            )
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verified_webhook(self, provider, payload):
        try:
            if payload.get("type") != "payment":
                return {"event_type": payload.get("type", "unknown")}
            data = self._request(
                provider, "GET", f"v1/payments/{path_id(payload['data']['id'])}"
            )
            if str(data.get("id")) != str(payload["data"]["id"]):
                raise PaymentProviderError("payment_reference_mismatch")
            if data.get("status") != "approved":
                return {"event_type": "payment.updated"}
            result = self._verification(data)
            return {
                "event_type": "payment.captured",
                "provider_order_id": result.provider_order_id,
                "provider_payment_id": result.provider_payment_id,
                "amount": str(result.amount),
                "currency": result.currency,
                "status": "captured",
                "major_amount": True,
            }
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error
