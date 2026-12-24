import hashlib
import hmac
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
from .helpers import checkout_url, major_amount, minor_amount, provider_secret


class PhonePePaymentAdapter(BasePaymentProviderAdapter):
    default_base_url = "https://api.phonepe.com/apis/pg"
    default_auth_url = "https://api.phonepe.com/apis/identity-manager/v1/oauth/token"

    def _open(self, provider, request):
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

    def _token(self, provider):
        client_id = provider_secret(
            provider,
            "key_id",
            "credentials_unavailable",
        )
        client_secret = provider_secret(
            provider,
            "key_secret",
            "credentials_unavailable",
        )
        data = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_version": str(
                    provider.configuration.get("client_version", "1")
                ),
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            provider.configuration.get("auth_url", self.default_auth_url),
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        result = self._open(provider, request)
        try:
            return result.get("token_type", "O-Bearer"), result["access_token"]
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def _request(self, provider, method, path, payload=None):
        token_type, token = self._token(provider)
        base_url = provider.configuration.get("base_url", self.default_base_url)
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/{path.lstrip('/')}",
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={
                "Accept": "application/json",
                "Authorization": f"{token_type} {token}",
                "Content-Type": "application/json",
            },
            method=method,
        )
        return self._open(provider, request)

    def create_order(self, provider, payment):
        if payment.currency.upper() != "INR":
            raise PaymentProviderError("unsupported_currency")
        payment_reference = str(payment.id).replace("-", "")
        merchant_order_id = f"AX-{payment_reference}-{payment.attempt_count}"
        data = self._request(
            provider,
            "POST",
            "checkout/v2/pay",
            {
                "merchantOrderId": merchant_order_id,
                "amount": minor_amount(payment.amount),
                "expireAfter": int(
                    provider.configuration.get("expire_after_seconds", 1200)
                ),
                "paymentFlow": {
                    "type": "PG_CHECKOUT",
                    "message": f"Order {payment.order.order_number}",
                    "merchantUrls": {
                        "redirectUrl": checkout_url(provider, payment),
                    },
                },
                "metaInfo": {
                    "udf1": str(payment.id),
                    "udf2": str(payment.order_id),
                },
            },
        )
        try:
            return PaymentOrderResult(
                provider_order_id=merchant_order_id,
                amount=payment.amount,
                currency=payment.currency,
                status=data["state"],
                checkout_url=data["redirectUrl"],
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
                "checkout/v2/order/"
                f"{urllib.parse.quote(payment.provider_order_id, safe='')}"
                "/status?details=false&errorContext=true"
            ),
        )
        try:
            details = data["paymentDetails"][-1]
            if data["state"] != "COMPLETED" or details["state"] != "COMPLETED":
                raise PaymentProviderError("payment_not_captured")
            return PaymentVerificationResult(
                provider_order_id=payment.provider_order_id,
                provider_payment_id=details["transactionId"],
                amount=major_amount(data["amount"]),
                currency="INR",
                status="captured",
            )
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        credentials = provider_secret(
            provider,
            "webhook_secret",
            "webhook_secret_unavailable",
        )
        expected = hashlib.sha256(credentials.encode("utf-8")).hexdigest()
        supplied = (signature or "").strip()
        if supplied.lower().startswith("sha256 "):
            supplied = supplied[7:].strip()
        if not hmac.compare_digest(expected, supplied):
            raise PaymentProviderError("invalid_signature")
        return True

    def create_refund(self, provider, payment, refund):
        data = self._request(
            provider,
            "POST",
            "payments/v2/refund",
            {
                "merchantRefundId": str(refund.id),
                "originalMerchantOrderId": payment.provider_order_id,
                "amount": minor_amount(refund.amount),
            },
        )
        try:
            return RefundResult(
                provider_refund_id=data["refundId"],
                amount=major_amount(data["amount"]),
                currency="INR",
                status=("processed" if data["state"] == "COMPLETED" else "pending"),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def normalize_webhook(self, payload):
        try:
            event_type = payload["event"]
            entity = payload["payload"]
            if event_type == "checkout.order.completed":
                details = entity["paymentDetails"][-1]
                return {
                    "event_type": "payment.captured",
                    "provider_order_id": entity["merchantOrderId"],
                    "provider_payment_id": details["transactionId"],
                    "amount": entity["amount"],
                    "currency": "INR",
                    "status": "captured",
                }
            if event_type == "checkout.order.failed":
                details = entity.get("paymentDetails") or [{}]
                return {
                    "event_type": "payment.failed",
                    "provider_order_id": entity["merchantOrderId"],
                    "provider_payment_id": details[-1].get("transactionId", ""),
                }
            if event_type == "pg.refund.completed":
                return {
                    "event_type": "refund.processed",
                    "provider_refund_id": entity["refundId"],
                    "amount": entity["amount"],
                    "currency": "INR",
                    "status": "processed",
                }
            return {"event_type": event_type}
        except (KeyError, IndexError, TypeError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error
