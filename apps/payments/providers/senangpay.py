import hashlib
import hmac

from .base import PaymentOrderResult, PaymentProviderError
from .hosted import payment_reference
from .regional import RegionalAdapter, decode_payload


class SenangPayAdapter(RegionalAdapter):
    def create_order(self, provider, payment):
        from .launch import launch_url

        if payment.currency != "MYR":
            raise PaymentProviderError("unsupported_currency")
        reference = payment_reference(payment)
        detail = "Store_order"
        total = format(payment.amount, ".2f")
        secret = self.secret(provider)
        signature = hmac.new(
            secret.encode(),
            (secret + detail + total + reference).encode(),
            hashlib.sha256,
        ).hexdigest()
        merchant = self.key_id(provider)
        if not merchant.isdigit():
            raise PaymentProviderError("invalid_merchant_id")
        url = launch_url(
            provider,
            "senangpay-sandbox"
            if provider.configuration.get("sandbox")
            else "senangpay",
            {
                "_merchant": merchant,
                "detail": detail,
                "amount": total,
                "order_id": reference,
                "hash": signature,
                "email": payment.order.user.email,
            },
        )
        return PaymentOrderResult(
            reference, payment.amount, payment.currency, checkout_url=url
        )

    def verified(self, provider, reference):
        raise PaymentProviderError("awaiting_signed_payment_callback")

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        data = decode_payload(raw_body)
        secret = self.secret(provider)
        message = secret + "".join(
            str(data.get(key, ""))
            for key in ("status_id", "order_id", "transaction_id", "msg")
        )
        expected = hmac.new(
            secret.encode(), message.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, data.get("hash", "")):
            raise PaymentProviderError("invalid_signature")
        return True

    def verified_webhook(self, provider, payload):
        if str(payload.get("status_id")) != "1":
            return {"event_type": "payment.pending"}
        from apps.marketplace.models import OrderExtraCharge, WalletTopUp
        from apps.payments.models import Payment

        payment = Payment.objects.filter(
            provider=provider, provider_order_id=payload.get("order_id")
        ).first()
        if not payment:
            payment = WalletTopUp.objects.filter(
                provider=provider, provider_order_id=payload.get("order_id")
            ).first()
        if not payment:
            payment = OrderExtraCharge.objects.filter(
                provider=provider, provider_order_id=payload.get("order_id")
            ).first()
        if not payment or not payload.get("transaction_id"):
            raise PaymentProviderError("unknown_payment_reference")
        return {
            "event_type": "payment.captured",
            "provider_order_id": payment.provider_order_id,
            "provider_payment_id": payload["transaction_id"],
            "amount": str(payment.amount),
            "currency": payment.currency,
            "status": "captured",
            "major_amount": True,
        }
