import uuid

from django.db import models


class InstallationLicence(models.Model):
    """The CodeCanyon licence of this AnimoraX installation (one row only).

    Licence state never gates the storefront or customer data: an unactivated
    or lapsed installation keeps working and only shows admins a reminder.
    """

    class Environment(models.TextChoices):
        PRODUCTION = "production", "Production"
        STAGING = "staging", "Staging"

    SINGLETON_ID = 1

    id = models.PositiveSmallIntegerField(primary_key=True, default=SINGLETON_ID)
    installation_id = models.UUIDField(default=uuid.uuid4, editable=False)
    domain = models.CharField(max_length=253, blank=True)
    environment = models.CharField(
        max_length=16,
        choices=Environment.choices,
        default=Environment.PRODUCTION,
    )
    customer_email = models.EmailField(blank=True)
    purchase_code_hint = models.CharField(max_length=8, blank=True)
    token = models.TextField(blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=255, blank=True)
    latest_version = models.CharField(max_length=32, blank=True)
    release_notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "installation licence"

    def __str__(self):
        return self.domain or "Not activated"

    @classmethod
    def load(cls):
        licence, _ = cls.objects.get_or_create(pk=cls.SINGLETON_ID)
        return licence
