import uuid

from django.contrib.auth.models import AbstractUser
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower

from .managers import UserManager
from .otp.models import OTPProvider, OTPProviderAttempt, OTPProviderRule, OTPRequest

__all__ = (
    "OTPProvider",
    "OTPProviderAttempt",
    "OTPProviderRule",
    "OTPRequest",
    "SellerProfile",
    "User",
)


class User(AbstractUser):
    deleted_at = models.DateTimeField(null=True, blank=True, editable=False)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = None
    admin_scopes = models.JSONField(null=True, default=None, editable=False)
    email = models.EmailField(unique=True)
    mobile_number = models.CharField(
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        validators=[
            RegexValidator(
                regex=r"^\+[1-9]\d{7,14}$",
                message="Use an international mobile number in E.164 format.",
            )
        ],
    )
    billing_company_name = models.CharField(max_length=200, blank=True)
    billing_tax_country = models.CharField(max_length=2, default="IN", blank=True)
    billing_tax_type = models.CharField(
        max_length=12,
        blank=True,
        choices=(
            ("", "None"),
            ("gstin", "GSTIN"),
            ("vat", "VAT"),
            ("other", "Other tax ID"),
        ),
    )
    billing_tax_number = models.CharField(max_length=64, blank=True)

    class Meta(AbstractUser.Meta):
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="accounts_user_email_ci_unique",
            )
        ]

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    def __str__(self):
        return self.email


class CustomerAccountArchive(models.Model):
    user = models.OneToOneField(
        User, on_delete=models.PROTECT, related_name="closure_archive"
    )
    actor = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="customer_closures"
    )
    reason = models.TextField()
    profile = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Account archives are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Account archives must be retained for audit.")


class AdminWorkspaceSettings(models.Model):
    workspace_slug = models.SlugField(max_length=48, blank=True)


class BrowserRefreshRotation(models.Model):
    jti = models.CharField(max_length=255, primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    binding_hash = models.CharField(max_length=64)
    encrypted_tokens = models.BinaryField()
    expires_at = models.DateTimeField(db_index=True)


class SellerProfile(models.Model):
    class KycStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="seller_profile",
    )
    store_name = models.CharField(max_length=180)
    store_slug = models.SlugField(max_length=180, unique=True)
    onboarding_details = models.JSONField(default=dict, blank=True)
    description = models.TextField(blank=True)
    legal_name = models.CharField(max_length=180)
    tax_identifier = models.CharField(max_length=64, blank=True)
    support_email = models.EmailField(blank=True)
    support_mobile = models.CharField(
        max_length=20,
        blank=True,
        validators=[
            RegexValidator(
                regex=r"^$|^[+][1-9][0-9]{7,14}$",
                message="Use an international mobile number in E.164 format.",
            )
        ],
    )
    kyc_document_asset = models.OneToOneField(
        "common.MediaAsset",
        on_delete=models.PROTECT,
        related_name="seller_kyc_profile",
        null=True,
        blank=True,
    )
    kyc_document_url = models.URLField(max_length=500, blank=True)
    kyc_status = models.CharField(
        max_length=16,
        choices=KycStatus.choices,
        default=KycStatus.DRAFT,
    )
    rejection_reason = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name="reviewed_seller_profiles",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("store_name",)
        indexes = [
            models.Index(
                fields=("kyc_status", "submitted_at"), name="seller_kyc_queue_idx"
            )
        ]

    def __str__(self):
        return self.store_name
