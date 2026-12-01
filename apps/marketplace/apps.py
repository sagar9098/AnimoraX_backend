from django.apps import AppConfig


class MarketplaceConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.marketplace"

    def ready(self):
        from apps.payments.providers.registry import registry

        from . import signals  # noqa: F401
        from .wallets import ManualPayoutAdapter, WalletPaymentAdapter

        registry.register("wallet", WalletPaymentAdapter())
        registry.register("internal_cash", ManualPayoutAdapter())
