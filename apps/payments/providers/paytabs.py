import hashlib
import hmac

from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import checkout_url
from .hosted import amount, hosted_url, payment_reference
from .regional import RegionalAdapter, callback_url, normalized, request_json


class PayTabsAdapter(RegionalAdapter):
    hosts = {
        "sa": "secure.paytabs.sa",
        "ae": "secure.paytabs.com",
        "eg": "secure-egypt.paytabs.com",
        "om": "secure-oman.paytabs.com",
        "jo": "secure-jordan.paytabs.com",
        "global": "secure-global.paytabs.com",
    }

    def call(self, provider, path, data):
        region = provider.configuration.get("region", "global")
        if region not in self.hosts:
            raise PaymentProviderError("invalid_gateway_region")
        return request_json(
            f"https://{self.hosts[region]}/payment/{path}",
            {"profile_id": int(self.key_id(provider)), **data},
            {"Authorization": self.secret(provider)},
        )

    def create_order(self, provider, payment):
        result = self.call(
            provider,
            "request",
            {
                "tran_type": "sale",
                "tran_class": "ecom",
                "cart_id": payment_reference(payment),
                "cart_currency": payment.currency,
                "cart_amount": str(payment.amount),
                "cart_description": "Store order",
                "callback": callback_url(provider),
                "return": checkout_url(provider, payment),
                "customer_details": {
                    "name": payment.order.user.get_full_name()
                    or payment.order.user.email,
                    "email": payment.order.user.email,
                },
            },
        )
        if not result.get("tran_ref"):
            raise PaymentProviderError("checkout_creation_failed")
        return PaymentOrderResult(
            str(result["tran_ref"]),
            payment.amount,
            payment.currency,
            checkout_url=hosted_url(result.get("redirect_url")),
        )

    def verified(self, provider, reference):
        result = self.call(provider, "query", {"tran_ref": reference})
        if (
            result.get("tran_ref") != reference
            or result.get("payment_result", {}).get("response_status") != "A"
            or result.get("tran_type") not in {"Sale", "sale", "Capture", "capture"}
        ):
            raise PaymentProviderError("payment_not_captured")
        return PaymentVerificationResult(
            reference,
            reference,
            amount(result["cart_amount"]),
            result["cart_currency"],
            "captured",
        )

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        headers = {key.lower(): value for key, value in (headers or {}).items()}
        expected = hmac.new(
            self.secret(provider).encode(), raw_body, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, headers.get("signature", signature or "")):
            raise PaymentProviderError("invalid_signature")
        return True

    def verified_webhook(self, provider, payload):
        return normalized(self.verified(provider, payload["tran_ref"]))

    def create_refund(self, provider, payment, refund):
        result = self.call(
            provider,
            "request",
            {
                "tran_type": "refund",
                "tran_class": "ecom",
                "tran_ref": payment.provider_payment_id,
                "cart_id": str(refund.id),
                "cart_currency": refund.currency,
                "cart_amount": str(refund.amount),
                "cart_description": refund.reason[:255],
            },
        )
        if result.get("payment_result", {}).get(
            "response_status"
        ) != "A" or not result.get("tran_ref"):
            raise PaymentProviderError("refund_failed")
        return RefundResult(
            result["tran_ref"], refund.amount, refund.currency, "processed"
        )
