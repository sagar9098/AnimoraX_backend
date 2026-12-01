import base64
import hashlib
import hmac

from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import checkout_url, environment_secret
from .hosted import JsonHostedAdapter, amount, hosted_url, path_id, payment_reference


class FlutterwavePaymentAdapter(JsonHostedAdapter):
    default_base_url = "https://api.flutterwave.com/v3"

    def create_order(self, provider, payment):
        reference = payment_reference(payment)
        data = self._data(
            provider,
            "POST",
            "payments",
            {
                "tx_ref": reference,
                "amount": str(payment.amount),
                "currency": payment.currency,
                "redirect_url": checkout_url(provider, payment),
                "customer": {"email": self.customer_email(payment)},
                "customizations": {"title": f"Order {payment.order.order_number}"},
            },
        )
        return PaymentOrderResult(
            reference,
            payment.amount,
            payment.currency,
            checkout_url=hosted_url(data.get("link")),
        )

    def _verified(self, provider, reference):
        data = self._data(
            provider,
            "GET",
            f"transactions/verify_by_reference?tx_ref={path_id(reference)}",
        )
        if data.get("tx_ref") != reference or data.get("status") != "successful":
            raise PaymentProviderError("payment_not_captured")
        try:
            return PaymentVerificationResult(
                reference,
                str(data["id"]),
                amount(data["amount"]),
                data["currency"],
                "captured",
            )
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        if provider_payment_id != payment.provider_order_id:
            raise PaymentProviderError("payment_reference_mismatch")
        return self._verified(provider, payment.provider_order_id)

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        secret = environment_secret(
            provider.webhook_secret_env_var, "webhook_secret_unavailable"
        )
        modern = headers.get("flutterwave-signature")
        expected = base64.b64encode(
            hmac.new(secret.encode(), raw_body, hashlib.sha256).digest()
        ).decode()
        valid = (
            hmac.compare_digest(expected, modern)
            if modern
            else hmac.compare_digest(secret, headers.get("verif-hash", ""))
        )
        if not valid:
            raise PaymentProviderError("invalid_signature")
        return True

    def create_refund(self, provider, payment, refund):
        data = self._data(
            provider,
            "POST",
            f"transactions/{path_id(payment.provider_payment_id)}/refund",
            {
                "amount": str(refund.amount),
                "comments": refund.reason,
            },
        )
        try:
            status = data["status"].lower()
            if status in {"failed", "cancelled"}:
                raise PaymentProviderError("refund_failed")
            return RefundResult(
                str(data["id"]),
                amount(data["amount_refunded"]),
                refund.currency,
                "processed" if status == "completed" else "pending",
            )
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_provider_response") from error

    def verified_webhook(self, provider, payload):
        event = payload.get("event", "unknown")
        try:
            if (
                event == "charge.completed"
                and payload["data"].get("status") == "successful"
            ):
                result = self._verified(provider, payload["data"]["tx_ref"])
                return {
                    "event_type": "payment.captured",
                    "provider_order_id": result.provider_order_id,
                    "provider_payment_id": result.provider_payment_id,
                    "amount": str(result.amount),
                    "currency": result.currency,
                    "status": "captured",
                    "major_amount": True,
                }
            if event in {"refund.completed", "refund.status"}:
                data = self._data(
                    provider, "GET", f"refunds/{path_id(payload['data']['id'])}"
                )
                if data["status"].lower() == "completed":
                    transaction = self._data(
                        provider, "GET", f"transactions/{path_id(data['tx_id'])}/verify"
                    )
                    return {
                        "event_type": "refund.processed",
                        "provider_refund_id": str(data["id"]),
                        "amount": data["amount_refunded"],
                        "currency": transaction["currency"],
                        "status": "processed",
                        "major_amount": True,
                    }
            return {"event_type": event}
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error
