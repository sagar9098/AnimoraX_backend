from django.apps import AppConfig


class EngagementConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.engagement"
    verbose_name = "Reviews, notifications, and support"

    def ready(self):
        from . import order_notifications  # noqa: F401  (signal registration)
