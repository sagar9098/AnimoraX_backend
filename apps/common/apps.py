from django.apps import AppConfig


class CommonConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.common"
    label = "common"

    def ready(self):
        from .cache_signals import connect

        connect()
        from . import cache_checks  # noqa: F401
        from .storage_signals import connect as connect_storage

        connect_storage()
