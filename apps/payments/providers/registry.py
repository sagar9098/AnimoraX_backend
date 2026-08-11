from .manual import ManualPaymentAdapter
from .razorpay import RazorpayPaymentAdapter


class PaymentProviderRegistry:
    def __init__(self):
        self._adapters = {}

    def register(self, code, adapter):
        self._adapters[code] = adapter

    def get(self, code):
        try:
            return self._adapters[code]
        except KeyError as error:
            raise LookupError(f"Unknown payment adapter: {code}") from error


registry = PaymentProviderRegistry()
registry.register("manual", ManualPaymentAdapter())
registry.register("razorpay", RazorpayPaymentAdapter())
