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
    checkout_url: str = ""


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

    def verify_webhook(self, provider, raw_body, signature, headers=None):
        raise NotImplementedError

    def create_refund(self, provider, payment, refund):
        raise NotImplementedError

    def normalize_webhook(self, payload):
        try:
            event_type = payload["event"]
            if event_type.startswith("payment."):
                entity = payload["payload"]["payment"]["entity"]
                return {
                    "event_type": event_type,
                    "provider_order_id": entity["order_id"],
                    "provider_payment_id": entity.get("id", ""),
                    "amount": entity.get("amount"),
                    "currency": entity.get("currency", ""),
                    "status": entity.get("status", ""),
                }
            if event_type == "refund.processed":
                entity = payload["payload"]["refund"]["entity"]
                return {
                    "event_type": event_type,
                    "provider_refund_id": entity["id"],
                    "amount": entity["amount"],
                    "currency": entity["currency"],
                    "status": entity["status"],
                }
            return {"event_type": event_type}
        except (KeyError, TypeError) as error:
            raise PaymentProviderError("invalid_webhook_payload") from error
