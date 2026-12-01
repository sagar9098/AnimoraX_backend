from .bkash import BkashAdapter
from .flutterwave import FlutterwavePaymentAdapter
from .liqpay import LiqPayAdapter
from .manual import ManualPaymentAdapter
from .mercadopago import MercadoPagoPaymentAdapter
from .paymob import PaymobAdapter
from .paypal import PayPalPaymentAdapter
from .paystack import PaystackPaymentAdapter
from .paytabs import PayTabsAdapter
from .paytm import PaytmAdapter
from .phonepe import PhonePePaymentAdapter
from .razorpay import RazorpayPaymentAdapter
from .senangpay import SenangPayAdapter
from .sslcommerz import SSLCommerzAdapter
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
registry.register("paystack", PaystackPaymentAdapter())
registry.register("flutterwave", FlutterwavePaymentAdapter())
registry.register("mercadopago", MercadoPagoPaymentAdapter())
registry.register("bkash", BkashAdapter())
registry.register("sslcommerz", SSLCommerzAdapter())
registry.register("liqpay", LiqPayAdapter())
registry.register("paymob", PaymobAdapter())
registry.register("paytabs", PayTabsAdapter())
registry.register("paytm", PaytmAdapter())
registry.register("senangpay", SenangPayAdapter())
