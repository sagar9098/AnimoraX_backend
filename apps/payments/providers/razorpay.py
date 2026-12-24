import base64
import json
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
    hmac_matches,
    major_amount,
    minor_amount,
    provider_secret,
)


class RazorpayPaymentAdapter(BasePaymentProviderAdapter):
    default_base_url = "https://api.razorpay.com/v1"

    def _credentials(self, provider):
        key_id = provider_secret(
            provider,
            "key_id",
            "credentials_unavailable",
        )
        key_secret = provider_secret(
            provider,
            "key_secret",
            "credentials_unavailable",
        )
        return key_id, key_secret

    def _request(self, provider, method, path, payload=None, extra_headers=None):
        key_id, key_secret = self._credentials(provider)
        base_url = provider.configuration.get("base_url", self.default_base_url)
        timeout = int(provider.configuration.get("timeout_seconds", 10))
        data = None
        headers = {
            "Accept": "application/json",
            "Authorization": "Basic "
            + base64.b64encode(f"{key_id}:{key_secret}".encode()).decode("ascii"),
        }
        headers.update(extra_headers or {})
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/{path.lstrip('/')}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with safe_urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (
            urllib.error.HTTPError,
            urllib.error.URLError,
            TimeoutError,
            ValueError,
        ) as error:
            raise PaymentProviderError("provider_unavailable") from error

    def create_order(self, provider, payment):
        data = self._request(
            provider,
            "POST",
            "orders",
            {
                "amount": minor_amount(payment.amount),
                "currency": payment.currency,
                "receipt": (f"{payment.order.order_number}-{payment.attempt_count}"),
                "notes": {
                    "animorax_order_id": str(payment.order_id),
                    "animorax_payment_id": str(payment.id),
                },
            },
        )
        try:
            return PaymentOrderResult(
                provider_order_id=data["id"],
                amount=major_amount(data["amount"]),
                currency=data["currency"],
                status=data["status"],
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        _, key_secret = self._credentials(provider)
        message = f"{payment.provider_order_id}|{provider_payment_id}".encode()
        if not hmac_matches(key_secret, message, signature):
            raise PaymentProviderError("invalid_signature")
        data = self._request(
            provider,
            "GET",
            f"payments/{urllib.parse.quote(provider_payment_id, safe='')}",
        )
        try:
            return PaymentVerificationResult(
                provider_order_id=data["order_id"],
                provider_payment_id=data["id"],
                amount=major_amount(data["amount"]),
                currency=data["currency"],
                status=data["status"],
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        secret = provider_secret(
            provider,
            "webhook_secret",
            "webhook_secret_unavailable",
        )
        if not hmac_matches(secret, raw_body, signature):
            raise PaymentProviderError("invalid_signature")
        return True

    def create_refund(self, provider, payment, refund):
        if not payment.provider_payment_id:
            raise PaymentProviderError("payment_reference_missing")
        data = self._request(
            provider,
            "POST",
            (
                "payments/"
                f"{urllib.parse.quote(payment.provider_payment_id, safe='')}/refund"
            ),
            {
                "amount": minor_amount(refund.amount),
                "notes": {
                    "animorax_refund_id": str(refund.id),
                    "reason": refund.reason,
                },
            },
            extra_headers={
                "X-Refund-Idempotency": refund.idempotency_key,
            },
        )
        try:
            return RefundResult(
                provider_refund_id=data["id"],
                amount=major_amount(data["amount"]),
                currency=data["currency"],
                status=data["status"],
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error
