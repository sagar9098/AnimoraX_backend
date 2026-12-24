import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from apps.common.outbound import urlopen as safe_urlopen

from .base import (
    BasePaymentProviderAdapter,
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import checkout_url, provider_secret


class PayPalPaymentAdapter(BasePaymentProviderAdapter):
    default_base_url = "https://api-m.paypal.com"

    def _credentials(self, provider):
        return (
            provider_secret(provider, "key_id", "credentials_unavailable"),
            provider_secret(
                provider,
                "key_secret",
                "credentials_unavailable",
            ),
        )

    def _token(self, provider):
        client_id, secret = self._credentials(provider)
        base_url = provider.configuration.get("base_url", self.default_base_url)
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/v1/oauth2/token",
            data=b"grant_type=client_credentials",
            headers={
                "Accept": "application/json",
                "Authorization": "Basic "
                + base64.b64encode(f"{client_id}:{secret}".encode()).decode(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        data = self._open(provider, request)
        try:
            return data["access_token"]
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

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

    def _request(self, provider, method, path, payload=None, headers=None):
        base_url = provider.configuration.get("base_url", self.default_base_url)
        request_headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._token(provider)}",
            "Content-Type": "application/json",
        }
        request_headers.update(headers or {})
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/{path.lstrip('/')}",
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers=request_headers,
            method=method,
        )
        return self._open(provider, request)

    def create_order(self, provider, payment):
        data = self._request(
            provider,
            "POST",
            "v2/checkout/orders",
            {
                "intent": "CAPTURE",
                "purchase_units": [
                    {
                        "reference_id": str(payment.id),
                        "custom_id": str(payment.order_id),
                        "amount": {
                            "currency_code": payment.currency.upper(),
                            "value": str(payment.amount),
                        },
                    }
                ],
                "payment_source": {
                    "paypal": {
                        "experience_context": {
                            "return_url": checkout_url(provider, payment),
                            "cancel_url": checkout_url(
                                provider,
                                payment,
                                (
                                    "cancel_url"
                                    if provider.configuration.get("cancel_url")
                                    else "return_url"
                                ),
                            ),
                            "user_action": "PAY_NOW",
                        }
                    }
                },
            },
            headers={"PayPal-Request-Id": str(payment.id)},
        )
        try:
            approval_url = next(
                link["href"] for link in data["links"] if link["rel"] == "payer-action"
            )
            return PaymentOrderResult(
                provider_order_id=data["id"],
                amount=payment.amount,
                currency=payment.currency,
                status=data["status"],
                checkout_url=approval_url,
            )
        except (KeyError, StopIteration, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        if provider_payment_id != payment.provider_order_id:
            raise PaymentProviderError("payment_reference_mismatch")
        data = self._request(
            provider,
            "POST",
            (
                "v2/checkout/orders/"
                f"{urllib.parse.quote(payment.provider_order_id, safe='')}/capture"
            ),
            {},
            headers={"PayPal-Request-Id": f"capture-{payment.id}"},
        )
        try:
            capture = data["purchase_units"][0]["payments"]["captures"][0]
            return PaymentVerificationResult(
                provider_order_id=data["id"],
                provider_payment_id=capture["id"],
                amount=Decimal(capture["amount"]["value"]),
                currency=capture["amount"]["currency_code"],
                status="captured" if capture["status"] == "COMPLETED" else "",
            )
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        headers = {str(key).lower(): value for key, value in (headers or {}).items()}
        webhook_id = provider_secret(
            provider,
            "webhook_secret",
            "webhook_secret_unavailable",
        )
        try:
            event = json.loads(raw_body.decode("utf-8"))
            payload = {
                "auth_algo": headers["paypal-auth-algo"],
                "cert_url": headers["paypal-cert-url"],
                "transmission_id": headers["paypal-transmission-id"],
                "transmission_sig": headers.get(
                    "paypal-transmission-sig",
                    signature,
                ),
                "transmission_time": headers["paypal-transmission-time"],
                "webhook_id": webhook_id,
                "webhook_event": event,
            }
            if not payload["transmission_sig"]:
                raise KeyError("paypal-transmission-sig")
        except (KeyError, UnicodeDecodeError, ValueError) as error:
            raise PaymentProviderError("invalid_signature") from error
        result = self._request(
            provider,
            "POST",
            "v1/notifications/verify-webhook-signature",
            payload,
        )
        if result.get("verification_status") != "SUCCESS":
            raise PaymentProviderError("invalid_signature")
        return True

    def create_refund(self, provider, payment, refund):
        if not payment.provider_payment_id:
            raise PaymentProviderError("payment_reference_missing")
        data = self._request(
            provider,
            "POST",
            (
                "v2/payments/captures/"
                f"{urllib.parse.quote(payment.provider_payment_id, safe='')}/refund"
            ),
            {
                "amount": {
                    "value": str(refund.amount),
                    "currency_code": refund.currency.upper(),
                },
                "note_to_payer": refund.reason[:255],
            },
            headers={"PayPal-Request-Id": refund.idempotency_key},
        )
        try:
            return RefundResult(
                provider_refund_id=data["id"],
                amount=Decimal(data["amount"]["value"]),
                currency=data["amount"]["currency_code"],
                status=(
                    "processed"
                    if data["status"] == "COMPLETED"
                    else data["status"].lower()
                ),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def normalize_webhook(self, payload):
        try:
            event_type = payload["event_type"]
            entity = payload["resource"]
            if event_type == "PAYMENT.CAPTURE.COMPLETED":
                return {
                    "event_type": "payment.captured",
                    "provider_order_id": entity["supplementary_data"]["related_ids"][
                        "order_id"
                    ],
                    "provider_payment_id": entity["id"],
                    "amount": entity["amount"]["value"],
                    "currency": entity["amount"]["currency_code"],
                    "status": "captured",
                    "major_amount": True,
                }
            if event_type in {
                "PAYMENT.CAPTURE.DENIED",
                "CHECKOUT.PAYMENT-APPROVAL.REVERSED",
            }:
                return {
                    "event_type": "payment.failed",
                    "provider_order_id": entity["supplementary_data"]["related_ids"][
                        "order_id"
                    ],
                    "provider_payment_id": entity.get("id", ""),
                }
            if event_type == "PAYMENT.CAPTURE.REFUNDED":
                return {
                    "event_type": "refund.processed",
                    "provider_refund_id": entity["id"],
                    "amount": entity["amount"]["value"],
                    "currency": entity["amount"]["currency_code"],
                    "status": "processed",
                    "major_amount": True,
                }
            return {"event_type": event_type}
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error
