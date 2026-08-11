from dataclasses import dataclass
from decimal import Decimal


class PaymentProviderError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PaymentOrderResult:
    provider_order_id: str
    amount: Decimal
    currency: str
    status: str = "created"


@dataclass(frozen=True)
class PaymentVerificationResult:
    provider_order_id: str
    provider_payment_id: str
    amount: Decimal
    currency: str
    status: str


@dataclass(frozen=True)
class RefundResult:
    provider_refund_id: str
    amount: Decimal
    currency: str
    status: str


class BasePaymentProviderAdapter:
    def create_order(self, provider, payment):
        raise NotImplementedError

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        raise NotImplementedError

    def verify_webhook(self, provider, raw_body, signature):
        raise NotImplementedError

    def create_refund(self, provider, payment, refund):
        raise NotImplementedError
