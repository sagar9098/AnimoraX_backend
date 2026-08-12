import uuid

from .base import (
    BasePaymentProviderAdapter,
    PaymentOrderResult,
    PaymentProviderError,
    PaymentVerificationResult,
    RefundResult,
)
from .helpers import environment_secret, hmac_matches


class ManualPaymentAdapter(BasePaymentProviderAdapter):
    def _secret(self, provider):
        return environment_secret(
            provider.key_secret_env_var,
            "credentials_unavailable",
        )

    def create_order(self, provider, payment):
        return PaymentOrderResult(
            provider_order_id=(
                f"manual_order_{payment.id.hex}_{payment.attempt_count}"
            ),
            amount=payment.amount,
            currency=payment.currency,
        )

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        message = f"{payment.provider_order_id}|{provider_payment_id}".encode()
        if not hmac_matches(self._secret(provider), message, signature):
            raise PaymentProviderError("invalid_signature")
        return PaymentVerificationResult(
            provider_order_id=payment.provider_order_id,
            provider_payment_id=provider_payment_id,
            amount=payment.amount,
            currency=payment.currency,
            status="captured",
        )

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        secret = environment_secret(
            provider.webhook_secret_env_var,
            "webhook_secret_unavailable",
        )
        if not hmac_matches(secret, raw_body, signature):
            raise PaymentProviderError("invalid_signature")
        return True

    def create_refund(self, provider, payment, refund):
        return RefundResult(
            provider_refund_id=f"manual_refund_{uuid.uuid4().hex}",
            amount=refund.amount,
            currency=refund.currency,
            status="processed",
        )
