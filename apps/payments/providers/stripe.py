import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from apps.common.outbound import urlopen as safe_urlopen

from .base import (
    BasePaymentProviderAdapter,
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import (
    checkout_url,
    currency_major_amount,
    currency_minor_amount,
    provider_secret,
)


class StripePaymentAdapter(BasePaymentProviderAdapter):
    default_base_url = "https://api.stripe.com/v1"

    def _request(self, provider, method, path, payload=None):
        secret = provider_secret(
            provider,
            "key_secret",
            "credentials_unavailable",
        )
        base_url = provider.configuration.get("base_url", self.default_base_url)
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {secret}",
        }
        data = None
        if payload is not None:
            data = urllib.parse.urlencode(payload).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/{path.lstrip('/')}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with safe_urlopen(
                request,
                timeout=int(provider.configuration.get("timeout_seconds", 10)),
            ) as response:
                return json.loads(response.read().decode("utf-8"))
        except (
            urllib.error.HTTPError,
            urllib.error.URLError,
            TimeoutError,
            ValueError,
        ) as error:
            raise PaymentProviderError("provider_unavailable") from error

    def create_order(self, provider, payment):
        success_url = checkout_url(provider, payment)
        cancel_url = checkout_url(
            provider,
            payment,
            "cancel_url" if provider.configuration.get("cancel_url") else "return_url",
        )
        data = self._request(
            provider,
            "POST",
            "checkout/sessions",
            {
                "mode": "payment",
                "success_url": success_url,
                "cancel_url": cancel_url,
                "client_reference_id": str(payment.id),
                "line_items[0][quantity]": 1,
                "line_items[0][price_data][currency]": payment.currency.lower(),
                "line_items[0][price_data][unit_amount]": currency_minor_amount(
                    payment.amount,
                    payment.currency,
                ),
                "line_items[0][price_data][product_data][name]": (
                    f"Order {payment.order.order_number}"
                ),
                "metadata[animorax_order_id]": str(payment.order_id),
                "metadata[animorax_payment_id]": str(payment.id),
            },
        )
        try:
            return PaymentOrderResult(
                provider_order_id=data["id"],
                amount=currency_major_amount(
                    data["amount_total"],
                    data["currency"],
                ),
                currency=data["currency"],
                status=data["payment_status"],
                checkout_url=data["url"],
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        if provider_payment_id != payment.provider_order_id:
            raise PaymentProviderError("payment_reference_mismatch")
        data = self._request(
            provider,
            "GET",
            (
                "checkout/sessions/"
                f"{urllib.parse.quote(payment.provider_order_id, safe='')}"
            ),
        )
        try:
            if data["payment_status"] != "paid" or not data["payment_intent"]:
                raise PaymentProviderError("payment_not_captured")
            return PaymentVerificationResult(
                provider_order_id=data["id"],
                provider_payment_id=data["payment_intent"],
                amount=currency_major_amount(
                    data["amount_total"],
                    data["currency"],
                ),
                currency=data["currency"],
                status="captured",
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        secret = provider_secret(
            provider,
            "webhook_secret",
            "webhook_secret_unavailable",
        )
        values = {}
        for part in (signature or "").split(","):
            key, separator, value = part.partition("=")
            if separator:
                values.setdefault(key, []).append(value)
        try:
            timestamp = int(values["t"][0])
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_signature") from error
        tolerance = int(provider.configuration.get("webhook_tolerance_seconds", 300))
        if abs(int(time.time()) - timestamp) > tolerance:
            raise PaymentProviderError("invalid_signature")
        expected = hmac.new(
            secret.encode("utf-8"),
            str(timestamp).encode("ascii") + b"." + raw_body,
            hashlib.sha256,
        ).hexdigest()
        if not any(
            hmac.compare_digest(expected, value) for value in values.get("v1", [])
        ):
            raise PaymentProviderError("invalid_signature")
        return True

    def create_refund(self, provider, payment, refund):
        if not payment.provider_payment_id:
            raise PaymentProviderError("payment_reference_missing")
        data = self._request(
            provider,
            "POST",
            "refunds",
            {
                "payment_intent": payment.provider_payment_id,
                "amount": currency_minor_amount(
                    refund.amount,
                    refund.currency,
                ),
                "metadata[animorax_refund_id]": str(refund.id),
            },
        )
        try:
            return RefundResult(
                provider_refund_id=data["id"],
                amount=currency_major_amount(
                    data["amount"],
                    data["currency"],
                ),
                currency=data["currency"],
                status=(
                    "processed" if data["status"] == "succeeded" else data["status"]
                ),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def normalize_webhook(self, payload):
        try:
            event_type = payload["type"]
            entity = payload["data"]["object"]
            if (
                event_type == "checkout.session.completed"
                and entity.get("payment_status") == "paid"
            ) or event_type == "checkout.session.async_payment_succeeded":
                return {
                    "event_type": "payment.captured",
                    "provider_order_id": entity["id"],
                    "provider_payment_id": entity["payment_intent"],
                    "amount": entity["amount_total"],
                    "currency": entity["currency"],
                    "status": "captured",
                }
            if event_type == "checkout.session.async_payment_failed":
                return {
                    "event_type": "payment.failed",
                    "provider_order_id": entity["id"],
                    "provider_payment_id": entity.get("payment_intent", ""),
                }
            if event_type == "refund.updated" and entity.get("status") == "succeeded":
                return {
                    "event_type": "refund.processed",
                    "provider_refund_id": entity["id"],
                    "amount": entity["amount"],
                    "currency": entity["currency"],
                    "status": "processed",
                }
            return {"event_type": event_type}
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error
