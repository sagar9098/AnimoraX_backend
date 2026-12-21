from django.core.management.base import BaseCommand

from apps.shipping.models import ShippingProvider


class Command(BaseCommand):
    help = "Add supported carriers, inactive until store accounts are configured."

    def handle(self, *args, **options):
        providers = (
            ("delhivery", "Delhivery"),
            ("shiprocket", "Shiprocket"),
            ("shiprocket_native", "Shiprocket direct API (India)"),
            ("australia_post_native", "Australia Post direct domestic API"),
            ("easyship_native", "Easyship direct API"),
            ("dhl_express_native", "DHL Express direct API"),
            ("dtdc", "DTDC"),
            ("xpressbees", "XpressBees"),
            ("dhl_express", "DHL Express"),
            ("australia_post", "Australia Post"),
            ("canada_post", "Canada Post"),
            ("usps", "USPS"),
            ("royal_mail", "Royal Mail"),
            ("easyship", "Easyship"),
            ("shippo", "Shippo"),
            ("shippo_native", "Shippo direct API"),
            ("easypost", "EasyPost"),
            ("easypost_native", "EasyPost direct API"),
            ("sendcloud", "Sendcloud"),
        )
        for priority, (adapter, name) in enumerate(providers, 100):
            existing = ShippingProvider.objects.filter(adapter_code=adapter).first()
            if existing:
                self.stdout.write(f"{name}: existing configuration preserved")
                continue
            _, created = ShippingProvider.objects.get_or_create(
                code=adapter.replace("_", "-"),
                defaults={
                    "name": name,
                    "adapter_code": adapter,
                    "credential_env_var": f"{adapter.upper()}_CREDENTIALS",
                    "webhook_secret_env_var": f"{adapter.upper()}_WEBHOOK_SECRET",
                    "priority": priority,
                    "is_active": False,
                    "is_global_default": False,
                },
            )
            result = "added (inactive)" if created else "existing record preserved"
            self.stdout.write(f"{name}: {result}")
