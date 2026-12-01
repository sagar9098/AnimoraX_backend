from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import checkout_url
from .hosted import amount, hosted_url
from .regional import (
    RegionalAdapter,
    callback_url,
    decode_payload,
    normalized,
    request_json,
)


class SSLCommerzAdapter(RegionalAdapter):
    def base(self, provider):
        return (
            "https://sandbox.sslcommerz.com"
            if provider.configuration.get("sandbox")
            else "https://securepay.sslcommerz.com"
        )

    def credentials(self, provider):
        return {
            "store_id": self.key_id(provider),
            "store_passwd": self.secret(provider),
        }

    def create_order(self, provider, payment):
        reference = f"{payment.id.hex[:24]}{payment.attempt_count:04d}"
        user = payment.order.user
        address = getattr(payment.order, "address_snapshot", {})
        result = request_json(
            self.base(provider) + "/gwprocess/v4/api.php",
            {
                **self.credentials(provider),
                "total_amount": str(payment.amount),
                "currency": payment.currency,
                "tran_id": reference,
                "success_url": checkout_url(provider, payment),
                "fail_url": checkout_url(provider, payment),
                "cancel_url": checkout_url(provider, payment),
                "ipn_url": callback_url(provider),
                "cus_name": user.get_full_name() or user.email,
                "cus_email": user.email,
                "cus_phone": user.mobile_number,
                "cus_add1": address.get("address_line_1", ""),
                "cus_city": address.get("city", ""),
                "cus_country": address.get("country_code", "BD"),
                "shipping_method": "NO",
                "product_name": "Store order",
                "product_category": "General",
                "product_profile": "general",
            },
            form=True,
        )
        if result.get("status") != "SUCCESS":
            raise PaymentProviderError("checkout_creation_failed")
        return PaymentOrderResult(
            reference,
            payment.amount,
            payment.currency,
            checkout_url=hosted_url(result.get("GatewayPageURL")),
        )

    def verified(self, provider, reference):
        result = request_json(
            self.base(provider) + "/validator/api/merchantTransIDvalidationAPI.php",
            {
                **self.credentials(provider),
                "tran_id": reference,
                "format": "json",
            },
            method="GET",
        )
        for item in result.get("element", []):
            if item.get("tran_id") == reference and item.get("status") in {
                "VALID",
                "VALIDATED",
            }:
                if str(item.get("risk_level", "1")) != "0":
                    raise PaymentProviderError("payment_risk_review_required")
                return PaymentVerificationResult(
                    reference,
                    str(item["bank_tran_id"]),
                    amount(item["currency_amount"]),
                    item["currency_type"],
                    "captured",
                )
        raise PaymentProviderError("payment_not_captured")

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        self.verified(provider, str(decode_payload(raw_body).get("tran_id", "")))
        return True

    def verified_webhook(self, provider, payload):
        return normalized(self.verified(provider, str(payload.get("tran_id", ""))))

    def create_refund(self, provider, payment, refund):
        result = request_json(
            self.base(provider) + "/validator/api/merchantTransIDvalidationAPI.php",
            {
                **self.credentials(provider),
                "bank_tran_id": payment.provider_payment_id,
                "refund_amount": str(refund.amount),
                "refund_remarks": refund.reason[:255],
                "refe_id": str(refund.id),
                "v": 1,
                "format": "json",
            },
            method="GET",
        )
        if result.get("status") not in {"success", "processing"} or not result.get(
            "refund_ref_id"
        ):
            raise PaymentProviderError("refund_failed")
        return RefundResult(
            str(result["refund_ref_id"]), refund.amount, refund.currency, "pending"
        )
