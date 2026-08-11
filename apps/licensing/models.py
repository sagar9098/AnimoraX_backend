import uuid

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


class LicenseProduct(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=160)
    envato_item_id = models.PositiveBigIntegerField(unique=True)
    current_version = models.CharField(max_length=32)
    maximum_production_activations = models.PositiveSmallIntegerField(
        default=1, validators=(MinValueValidator(1),)
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)


class LicensePurchase(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        LicenseProduct, on_delete=models.PROTECT, related_name="purchases"
    )
    purchase_code_hash = models.CharField(max_length=64, unique=True)
    encrypted_purchase_code = models.TextField()
    buyer_username = models.CharField(max_length=160, blank=True)
    customer_email = models.EmailField()
    license_type = models.CharField(max_length=80)
    purchased_at = models.DateTimeField()
    supported_until = models.DateTimeField(null=True, blank=True)
    is_revoked = models.BooleanField(default=False)
    last_verified_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-purchased_at",)


class LicenseActivation(models.Model):
    class Environment(models.TextChoices):
        PRODUCTION = "production", "Production"
        STAGING = "staging", "Staging"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        DEACTIVATED = "deactivated", "Deactivated"
        TRANSFERRED = "transferred", "Transferred"
        REVOKED = "revoked", "Revoked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    purchase = models.ForeignKey(
        LicensePurchase, on_delete=models.PROTECT, related_name="activations"
    )
    installation_id = models.UUIDField()
    domain = models.CharField(max_length=253)
    environment = models.CharField(max_length=16, choices=Environment.choices)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ACTIVE
    )
    app_version = models.CharField(max_length=32)
    token_id = models.UUIDField(default=uuid.uuid4)
    activated_at = models.DateTimeField(auto_now_add=True)
    last_validated_at = models.DateTimeField()
    grace_expires_at = models.DateTimeField()
    deactivated_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-activated_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("purchase", "installation_id"),
                condition=Q(status="active"),
                name="license_active_installation_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=("domain", "status"), name="license_domain_status_idx")
        ]


LICENSE_ACTIVATION_STATUS_CHOICES = LicenseActivation.Status.choices


class LicenseRelease(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        LicenseProduct, on_delete=models.PROTECT, related_name="releases"
    )
    version = models.CharField(max_length=32)
    download_url = models.URLField(max_length=500)
    sha256 = models.CharField(max_length=64)
    release_notes = models.TextField(blank=True)
    requires_active_support = models.BooleanField(default=True)
    published_at = models.DateTimeField()
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("-published_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("product", "version"), name="license_release_version_uniq"
            )
        ]

    def clean(self):
        super().clean()
        if self.download_url and not self.download_url.startswith("https://"):
            raise ValidationError({"download_url": "Release downloads must use HTTPS."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class LicenseAuditEvent(models.Model):
    class Action(models.TextChoices):
        ACTIVATE = "activate", "Activate"
        VALIDATE = "validate", "Validate"
        DEACTIVATE = "deactivate", "Deactivate"
        TRANSFER = "transfer", "Transfer"
        RELEASE_CHECK = "release_check", "Release check"
        DOWNLOAD = "download", "Download"
        REJECT = "reject", "Reject"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    activation = models.ForeignKey(
        LicenseActivation,
        on_delete=models.SET_NULL,
        related_name="audit_events",
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=24, choices=Action.choices)
    domain = models.CharField(max_length=253, blank=True)
    installation_id = models.UUIDField(null=True, blank=True)
    safe_code = models.CharField(max_length=64, blank=True)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("action", "created_at"), name="license_audit_action_time_idx"
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("License audit events are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("License audit events are immutable.")
