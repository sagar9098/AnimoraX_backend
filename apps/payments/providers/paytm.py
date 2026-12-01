import json
from urllib.parse import urlencode

import paytmchecksum as PaytmChecksum

from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .hosted import amount
from .regional import (
    RegionalAdapter,
    callback_url,
    decode_payload,
    normalized,
    request_json,
)


class PaytmAdapter(RegionalAdapter):
    def base(self, provider):
        return (
            "https://securestage.paytmpayments.com"
            if provider.configuration.get("sandbox")
            else "https://secure.paytmpayments.com"
        )

    def call(self, provider, path, body):
        signature = PaytmChecksum.generateSignature(
            json.dumps(body, separators=(",", ":")), self.secret(provider)
        )
        result = request_json(
            self.base(provider) + path, {"body": body, "head": {"signature": signature}}
        )
        response_signature = result.get("head", {}).get("signature", "")
        data = result.get("body", {})
        if not response_signature or not PaytmChecksum.verifySignature(
            json.dumps(data, separators=(",", ":")),
            self.secret(provider),
            response_signature,
        ):
            raise PaymentProviderError("invalid_provider_signature")
        return data

    def create_order(self, provider, payment):
        from .launch import launch_url

        if payment.currency != "INR":
            raise PaymentProviderError("unsupported_currency")
        reference = f"AX{payment.id.hex}{payment.attempt_count}"
        mid = self.key_id(provider)
        data = self.call(
            provider,
            "/theia/api/v1/initiateTransaction?"
            + urlencode({"mid": mid, "orderId": reference}),
            {
                "requestType": "Payment",
                "mid": mid,
                "websiteName": provider.configuration.get(
                    "website_name",
                    "WEBSTAGING"
                    if provider.configuration.get("sandbox")
                    else "DEFAULT",
                ),
                "orderId": reference,
                "callbackUrl": callback_url(provider),
                "txnAmount": {"value": str(payment.amount), "currency": "INR"},
                "userInfo": {"custId": str(payment.order.user.id)},
            },
        )
        if data.get("resultInfo", {}).get("resultStatus") != "S" or not data.get(
            "txnToken"
        ):
            raise PaymentProviderError("checkout_creation_failed")
        url = launch_url(
            provider,
            "paytm-sandbox" if provider.configuration.get("sandbox") else "paytm",
            {"mid": mid, "orderId": reference, "txnToken": data["txnToken"]},
        )
        return PaymentOrderResult(
            reference, payment.amount, payment.currency, checkout_url=url
        )

    def verified(self, provider, reference):
        data = self.call(
            provider,
            "/v3/order/status",
            {"mid": self.key_id(provider), "orderId": reference},
        )
        if (
            data.get("orderId") != reference
            or data.get("mid") != self.key_id(provider)
            or data.get("resultInfo", {}).get("resultStatus") != "TXN_SUCCESS"
        ):
            raise PaymentProviderError("payment_not_captured")
        return PaymentVerificationResult(
            reference, str(data["txnId"]), amount(data["txnAmount"]), "INR", "captured"
        )

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        data = decode_payload(raw_body)
        signature = data.pop("CHECKSUMHASH", "")
        if not signature or not PaytmChecksum.verifySignature(
            data, self.secret(provider), signature
        ):
            raise PaymentProviderError("invalid_signature")
        return True

    def verified_webhook(self, provider, payload):
        return normalized(self.verified(provider, payload["ORDERID"]))

    def create_refund(self, provider, payment, refund):
        data = self.call(
            provider,
            "/refund/apply",
            {
                "mid": self.key_id(provider),
                "txnType": "REFUND",
                "orderId": payment.provider_order_id,
                "txnId": payment.provider_payment_id,
                "refId": str(refund.id),
                "refundAmount": str(refund.amount),
            },
        )
        if data.get("resultInfo", {}).get("resultStatus") not in {
            "PENDING",
            "TXN_SUCCESS",
        } or not data.get("refundId"):
            raise PaymentProviderError("refund_failed")
        return RefundResult(
            str(data["refundId"]),
            refund.amount,
            refund.currency,
            "processed"
            if data["resultInfo"]["resultStatus"] == "TXN_SUCCESS"
            else "pending",
        )
