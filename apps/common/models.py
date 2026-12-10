import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

STORAGE_BACKENDS = (
    ("local", "Local"),
    ("s3", "S3"),
    ("cloudinary", "Cloudinary"),
    ("custom_http", "Legacy HTTP gateway"),
)


class ApiRateBucket(models.Model):
    """Shared limiter fallback when Redis is unavailable; no request payloads."""

    key = models.CharField(max_length=64, primary_key=True)
    tokens = models.FloatField()
    updated_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(tokens__gte=0), name="api_bucket_nonnegative"
            )
        ]


class MediaStorageAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=20)
    location = models.CharField(max_length=64, unique=True)
    options = models.JSONField(default=dict)
    encrypted_credentials = models.BinaryField(default=bytes, editable=False)
    updated_at = models.DateTimeField(auto_now=True)


class MediaStorageSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    default_backend = models.CharField(
        max_length=20, default="local", choices=STORAGE_BACKENDS
    )
    default_account = models.ForeignKey(
        MediaStorageAccount, null=True, blank=True, on_delete=models.PROTECT
    )


class MediaStorageTask(models.Model):
    operation = models.CharField(max_length=12)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, default="pending", db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)


class DatabaseArchive(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    status = models.CharField(max_length=16)
    manifest = models.JSONField(default=dict)
    package_sha256 = models.CharField(max_length=64)
    target_database = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)


class MediaAsset(models.Model):
    class Purpose(models.TextChoices):
        PRODUCT_IMAGE = "product_image", "Product image"
        STOREFRONT_IMAGE = "storefront_image", "Storefront artwork"
        REVIEW_MEDIA = "review_media", "Review media"
        RETURN_EVIDENCE = "return_evidence", "Return evidence"
        SUPPORT_ATTACHMENT = "support_attachment", "Support attachment"
        SELLER_KYC = "seller_kyc", "Seller KYC"
        DIGITAL_PRODUCT = "digital_product", "Digital product file"

    class Status(models.TextChoices):
        ISSUED = "issued", "Issued"
        UPLOADING = "uploading", "Uploading"
        CLEAN = "clean", "Clean"
        QUARANTINED = "quarantined", "Quarantined"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="media_assets",
    )
    purpose = models.CharField(max_length=32, choices=Purpose.choices)
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=80)
    expected_size = models.PositiveBigIntegerField()
    size = models.PositiveBigIntegerField(null=True, blank=True)
    storage_key = models.CharField(max_length=500, unique=True)
    storage_backend = models.CharField(
        max_length=20, default="local", choices=STORAGE_BACKENDS
    )
    storage_account = models.ForeignKey(
        MediaStorageAccount, null=True, blank=True, on_delete=models.PROTECT
    )
    storage_metadata = models.JSONField(default=dict, blank=True)
    storage_revision = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ISSUED,
    )
    sha256 = models.CharField(max_length=64, blank=True)
    scan_reference = models.CharField(max_length=128, blank=True)
    safe_error_code = models.CharField(max_length=64, blank=True)
    expires_at = models.DateTimeField()
    uploaded_at = models.DateTimeField(null=True, blank=True)
    scanned_at = models.DateTimeField(null=True, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    claim_type = models.CharField(max_length=40, blank=True)
    claim_id = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("owner", "purpose", "status"),
                name="media_owner_purpose_idx",
            ),
            models.Index(
                fields=("status", "expires_at"), name="media_status_expiry_idx"
            ),
        ]
