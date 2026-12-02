import hashlib
import json

from django.core.cache import cache

from .base import (
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .hosted import amount, hosted_url, payment_reference
from .regional import (
    RegionalAdapter,
    callback_url,
    decode_payload,
    normalized,
    request_json,
)


class BkashAdapter(RegionalAdapter):
    def credentials(self, provider):
        try:
            data = json.loads(self.secret(provider))
            if not all(
                data.get(key)
                for key in ("app_key", "app_secret", "username", "password")
            ):
                raise ValueError
            return data
        except (ValueError, TypeError, AttributeError) as error:
            raise PaymentProviderError("credentials_unavailable") from error

    def base(self, provider):
        host = (
            "tokenized.sandbox.bka.sh"
            if provider.configuration.get("sandbox")
            else "tokenized.pay.bka.sh"
        )
        return f"https://{host}/v1.2.0-beta/tokenized/checkout/"

    def call(self, provider, path, payload):
        creds = self.credentials(provider)
        cache_key = (
            "bkash-token-"
            + hashlib.sha256(
                (self.secret(provider) + self.base(provider)).encode()
            ).hexdigest()
        )
        token = cache.get(cache_key)
        if not token:
            result = request_json(
                self.base(provider) + "token/grant",
                {"app_key": creds["app_key"], "app_secret": creds["app_secret"]},
                {"username": creds["username"], "password": creds["password"]},
            )
            token = result.get("id_token")
            if not token:
                raise PaymentProviderError("credentials_unavailable")
            cache.set(
                cache_key,
                token,
                max(30, min(int(result.get("expires_in", 3600)) - 60, 3500)),
            )
        return request_json(
            self.base(provider) + path,
            payload,
            {"Authorization": token, "X-APP-Key": creds["app_key"]},
        )

    def create_order(self, provider, payment):
        if payment.currency != "BDT":
            raise PaymentProviderError("unsupported_currency")
        data = self.call(
            provider,
            "create",
            {
                "mode": "0011",
                "payerReference": str(payment.order.user.id),
                "callbackURL": callback_url(provider),
                "amount": str(payment.amount),
                "currency": "BDT",
                "intent": "sale",
                "merchantInvoiceNumber": payment_reference(payment),
            },
        )
        if data.get("statusCode") != "0000" or not data.get("paymentID"):
            raise PaymentProviderError("checkout_creation_failed")
        return PaymentOrderResult(
            data["paymentID"],
            payment.amount,
            payment.currency,
            checkout_url=hosted_url(data.get("bkashURL")),
        )

    def verified(self, provider, reference):
        data = self.call(provider, "payment/status", {"paymentID": reference})
        if data.get("transactionStatus") != "Completed":
            try:
                data = self.call(provider, "execute", {"paymentID": reference})
            except PaymentProviderError:
                data = self.call(provider, "payment/status", {"paymentID": reference})
        if (
            data.get("paymentID") != reference
            or data.get("transactionStatus") != "Completed"
            or data.get("statusCode") != "0000"
        ):
            raise PaymentProviderError("payment_not_captured")
        return PaymentVerificationResult(
            reference,
            str(data["trxID"]),
            amount(data["amount"]),
            data["currency"],
            "captured",
        )

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        from apps.marketplace.models import OrderExtraCharge, WalletTopUp
        from apps.payments.models import Payment

        reference = decode_payload(raw_body).get("paymentID", "")
        if not (
            Payment.objects.filter(
                provider=provider, provider_order_id=reference
            ).exists()
            or OrderExtraCharge.objects.filter(
                provider=provider, provider_order_id=reference
            ).exists()
            or WalletTopUp.objects.filter(
                provider=provider, provider_order_id=reference
            ).exists()
        ):
            raise PaymentProviderError("unknown_payment_reference")
        self.verified(provider, reference)
        return True

    def verified_webhook(self, provider, payload):
        return normalized(self.verified(provider, payload["paymentID"]))

    def create_refund(self, provider, payment, refund):
        data = self.call(
            provider,
            "payment/refund",
            {
                "paymentID": payment.provider_order_id,
                "trxID": payment.provider_payment_id,
                "amount": str(refund.amount),
                "sku": str(refund.id),
                "reason": refund.reason[:255],
            },
        )
        if data.get("statusCode") != "0000" or not data.get("refundTrxID"):
            raise PaymentProviderError("refund_failed")
        return RefundResult(
            data["refundTrxID"],
            refund.amount,
            refund.currency,
            "processed" if data.get("transactionStatus") == "Completed" else "pending",
        )
