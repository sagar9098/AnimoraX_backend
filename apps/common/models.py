import uuid

from django.conf import settings
from django.db import models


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


class MediaAsset(models.Model):
    class Purpose(models.TextChoices):
        PRODUCT_IMAGE = "product_image", "Product image"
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
