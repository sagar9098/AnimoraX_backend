from django.apps import AppConfig


class InstallationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.installation"
    label = "installation"
    verbose_name = "Installation licence"
