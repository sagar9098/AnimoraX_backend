import base64
import hashlib
import hmac
import json

from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import checkout_url
from .hosted import amount, payment_reference
from .regional import (
    RegionalAdapter,
    callback_url,
    decode_payload,
    normalized,
    request_json,
)


class LiqPayAdapter(RegionalAdapter):
    def signed(self, provider, payload):
        data = base64.b64encode(
            json.dumps(
                {"version": 7, "public_key": self.key_id(provider), **payload},
                separators=(",", ":"),
            ).encode()
        ).decode()
        secret = self.secret(provider)
        signature = base64.b64encode(
            hashlib.sha3_256((secret + data + secret).encode()).digest()
        ).decode()
        return {"data": data, "signature": signature}

    def call(self, provider, payload):
        return request_json(
            "https://www.liqpay.ua/api/request",
            self.signed(provider, payload),
            form=True,
        )

    def create_order(self, provider, payment):
        from .launch import launch_url

        reference = payment_reference(payment)
        payload = self.signed(
            provider,
            {
                "action": "pay",
                "amount": str(payment.amount),
                "currency": payment.currency,
                "description": "Store order",
                "order_id": reference,
                "result_url": checkout_url(provider, payment),
                "server_url": callback_url(provider),
            },
        )
        return PaymentOrderResult(
            reference,
            payment.amount,
            payment.currency,
            checkout_url=launch_url(provider, "liqpay", payload),
        )

    def verified(self, provider, reference):
        data = self.call(provider, {"action": "status", "order_id": reference})
        if (
            data.get("order_id") != reference
            or data.get("status") != "success"
            or data.get("public_key") != self.key_id(provider)
        ):
            raise PaymentProviderError("payment_not_captured")
        return PaymentVerificationResult(
            reference,
            str(data["payment_id"]),
            amount(data["amount"]),
            data["currency"],
            "captured",
        )

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        payload = decode_payload(raw_body)
        data = payload.get("data", "")
        secret = self.secret(provider)
        expected = base64.b64encode(
            hashlib.sha3_256((secret + data + secret).encode()).digest()
        ).decode()
        if not hmac.compare_digest(expected, payload.get("signature", "")):
            raise PaymentProviderError("invalid_signature")
        return True

    def verified_webhook(self, provider, payload):
        try:
            value = json.loads(base64.b64decode(payload["data"], validate=True))
            return normalized(self.verified(provider, value["order_id"]))
        except (ValueError, KeyError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error

    def create_refund(self, provider, payment, refund):
        result = self.call(
            provider,
            {
                "action": "refund",
                "order_id": payment.provider_order_id,
                "amount": str(refund.amount),
            },
        )
        if result.get("status") not in {"reversed", "processing"}:
            raise PaymentProviderError("refund_failed")
        return RefundResult(
            str(result.get("payment_id", refund.id)),
            refund.amount,
            refund.currency,
            "processed" if result["status"] == "reversed" else "pending",
        )
