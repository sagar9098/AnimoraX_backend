from .manual import ManualPaymentAdapter
from .paypal import PayPalPaymentAdapter
from .phonepe import PhonePePaymentAdapter
from .razorpay import RazorpayPaymentAdapter
from .stripe import StripePaymentAdapter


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
registry.register("stripe", StripePaymentAdapter())
registry.register("paypal", PayPalPaymentAdapter())
registry.register("phonepe", PhonePePaymentAdapter())
