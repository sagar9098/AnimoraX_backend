from django.core.management.base import BaseCommand

from apps.payments.models import PaymentProvider


class Command(BaseCommand):
    help = "Add optional hosted gateways, disabled until the merchant configures keys."

    def handle(self, *args, **options):
        gateways = (
            ("phonepe", "PhonePe", ["IN"], ["INR"]),
            ("stripe", "Stripe", [], []),
            ("paypal", "PayPal", [], []),
            ("razorpay", "Razorpay", ["IN"], ["INR"]),
            ("bkash", "bKash", ["BD"], ["BDT"]),
            ("sslcommerz", "SSLCOMMERZ", ["BD"], ["BDT"]),
            ("liqpay", "LiqPay", ["UA"], ["UAH", "USD", "EUR"]),
            ("paytabs", "PayTabs", [], ["SAR", "AED", "EGP", "OMR", "JOD", "USD"]),
            (
                "paymob",
                "Paymob",
                ["EG", "OM", "SA", "AE"],
                ["EGP", "OMR", "SAR", "AED"],
            ),
            ("paytm", "Paytm", ["IN"], ["INR"]),
            ("senangpay", "senangPay", ["MY"], ["MYR"]),
            (
                "paystack",
                "Paystack",
                ["NG", "GH", "ZA", "KE", "CI"],
                ["NGN", "GHS", "ZAR", "KES", "XOF", "USD"],
            ),
            (
                "flutterwave",
                "Flutterwave",
                [],
                [
                    "NGN",
                    "GHS",
                    "KES",
                    "ZAR",
                    "USD",
                    "EUR",
                    "GBP",
                    "UGX",
                    "TZS",
                    "RWF",
                    "XAF",
                    "XOF",
                    "MWK",
                    "ZMW",
                ],
            ),
            (
                "mercadopago",
                "Mercado Pago",
                ["BR", "MX", "AR", "CL", "CO", "PE", "UY"],
                ["BRL", "MXN", "ARS", "CLP", "COP", "PEN", "UYU"],
            ),
        )
        for code, name, countries, currencies in gateways:
            _, created = PaymentProvider.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "adapter_code": code,
                    "key_id_env_var": f"{code.upper()}_KEY_ID",
                    "key_secret_env_var": f"{code.upper()}_SECRET_KEY",
                    "webhook_secret_env_var": f"{code.upper()}_WEBHOOK_SECRET",
                    "is_active": False,
                    "is_default": False,
                    "configuration": {
                        "return_url": "http://127.0.0.1:3000/account/orders/{order_id}",
                        "supported_countries": countries,
                        "supported_currencies": currencies,
                    },
                },
            )
            message = (
                "added (inactive)" if created else "existing configuration preserved"
            )
            self.stdout.write(f"{name}: {message}")
