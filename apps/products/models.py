import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from apps.catalogue.models import (
    Attribute,
    AttributeValue,
    Brand,
    Category,
    Unit,
)


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Product(TimeStampedModel):
    taxes = models.ManyToManyField(
        "marketplace.NamedTax", blank=True, related_name="assigned_products"
    )

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING = "pending", "Pending review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="products",
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="products",
    )
    brand = models.ForeignKey(
        Brand,
        on_delete=models.PROTECT,
        related_name="products",
        null=True,
        blank=True,
    )
    base_unit = models.ForeignKey(
        Unit,
        on_delete=models.PROTECT,
        related_name="products",
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=280)
    short_description = models.CharField(max_length=500, blank=True)
    description = models.TextField()
    search_keywords = models.TextField(blank=True)
    minimum_quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=1,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    maximum_quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    quantity_step = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=1,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    seo_title = models.CharField(max_length=255, blank=True)
    youtube_video_id = models.CharField(
        max_length=11,
        blank=True,
        validators=(
            RegexValidator(
                r"^[A-Za-z0-9_-]{11}$", "Enter an 11-character YouTube video ID."
            ),
        ),
    )
    seo_description = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    rejection_reason = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="reviewed_products",
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                F("seller"),
                Lower("slug"),
                name="prod_seller_slug_ci_uniq",
            ),
            models.CheckConstraint(
                condition=Q(minimum_quantity__gt=0),
                name="prod_min_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(quantity_step__gt=0),
                name="prod_qty_step_positive",
            ),
            models.CheckConstraint(
                condition=Q(maximum_quantity__isnull=True)
                | Q(maximum_quantity__gte=F("minimum_quantity")),
                name="prod_max_qty_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("seller", "status", "created_at"),
                name="prod_seller_status_time_idx",
            ),
            models.Index(
                fields=("category", "status", "created_at"),
                name="prod_category_status_idx",
            ),
            models.Index(
                fields=("status", "created_at"),
                name="prod_status_time_idx",
            ),
        ]

    def __str__(self):
        return self.name


PRODUCT_STATUS_CHOICES = Product.Status.choices


class ProductVariant(TimeStampedModel):
    hs_code = models.CharField(
        max_length=12, blank=True, validators=[RegexValidator(r"^\d{6,12}$")]
    )
    country_of_origin = models.CharField(
        max_length=2, blank=True, validators=[RegexValidator(r"^[A-Z]{2}$")]
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="variants",
    )
    title = models.CharField(max_length=255, blank=True)
    sku = models.CharField(max_length=100)
    barcode = models.CharField(max_length=100, blank=True)
    combination_key = models.CharField(max_length=1000, blank=True)
    mrp = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=(MinValueValidator(0),),
    )
    selling_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=(MinValueValidator(0),),
    )
    weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(0),),
    )
    length = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(0),),
    )
    width = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(0),),
    )
    height = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(0),),
    )
    requires_shipping = models.BooleanField(default=True)
    shipping_lead_days = models.PositiveSmallIntegerField(default=0)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("-is_default", "created_at")
        constraints = [
            models.UniqueConstraint(
                Lower("sku"),
                name="prod_variant_sku_ci_uniq",
            ),
            models.UniqueConstraint(
                Lower("barcode"),
                condition=~Q(barcode=""),
                name="prod_variant_barcode_ci_uniq",
            ),
            models.UniqueConstraint(
                fields=("product", "combination_key"),
                name="prod_variant_combination_uniq",
            ),
            models.UniqueConstraint(
                fields=("product",),
                condition=Q(is_default=True),
                name="prod_one_default_variant",
            ),
            models.CheckConstraint(
                condition=Q(mrp__gte=0) & Q(selling_price__gte=0),
                name="prod_variant_prices_positive",
            ),
            models.CheckConstraint(
                condition=Q(mrp__gte=F("selling_price")),
                name="prod_variant_mrp_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("product", "is_active"),
                name="prod_variant_active_idx",
            )
        ]

    def __str__(self):
        return self.title or self.sku


class ProductImage(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="images",
    )
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.CASCADE,
        related_name="images",
        null=True,
        blank=True,
    )
    asset = models.OneToOneField(
        "common.MediaAsset",
        on_delete=models.PROTECT,
        related_name="product_image",
        null=True,
        blank=True,
    )
    image_url = models.URLField(max_length=500, blank=True)
    alt_text = models.CharField(max_length=255, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)

    class Meta:
        ordering = ("sort_order", "created_at")
        constraints = [
            models.UniqueConstraint(
                fields=("product",),
                condition=Q(is_primary=True, variant__isnull=True),
                name="prod_one_primary_image",
            ),
            models.UniqueConstraint(
                fields=("variant",),
                condition=Q(is_primary=True, variant__isnull=False),
                name="prod_one_primary_variant_img",
            ),
        ]
        indexes = [
            models.Index(
                fields=("product", "sort_order"),
                name="prod_image_order_idx",
            )
        ]

    def clean(self):
        super().clean()
        if self.variant_id and self.variant.product_id != self.product_id:
            raise ValidationError(
                {"variant": "The image variant must belong to this product."}
            )

    def __str__(self):
        return self.alt_text or self.image_url or str(self.asset_id)


class ProductAttributeValue(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="specifications",
    )
    attribute = models.ForeignKey(
        Attribute,
        on_delete=models.PROTECT,
        related_name="product_values",
    )
    attribute_value = models.ForeignKey(
        AttributeValue,
        on_delete=models.PROTECT,
        related_name="product_values",
        null=True,
        blank=True,
    )
    value = models.TextField(blank=True)
    unit = models.ForeignKey(
        Unit,
        on_delete=models.PROTECT,
        related_name="product_attribute_values",
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ("attribute__name",)
        constraints = [
            models.UniqueConstraint(
                fields=("product", "attribute"),
                name="prod_attribute_value_uniq",
            ),
            models.CheckConstraint(
                condition=~Q(value="", attribute_value__isnull=True),
                name="prod_attribute_has_value",
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.attribute_value_id
            and self.attribute_value.attribute_id != self.attribute_id
        ):
            raise ValidationError(
                {
                    "attribute_value": (
                        "The selected value must belong to this attribute."
                    )
                }
            )

    def __str__(self):
        return f"{self.product} — {self.attribute}"


class ProductVariantAttribute(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.CASCADE,
        related_name="attribute_assignments",
    )
    attribute = models.ForeignKey(
        Attribute,
        on_delete=models.PROTECT,
        related_name="variant_values",
    )
    attribute_value = models.ForeignKey(
        AttributeValue,
        on_delete=models.PROTECT,
        related_name="variant_values",
    )

    class Meta:
        ordering = ("attribute__name",)
        constraints = [
            models.UniqueConstraint(
                fields=("variant", "attribute"),
                name="prod_variant_attr_uniq",
            )
        ]

    def clean(self):
        super().clean()
        if self.attribute_value.attribute_id != self.attribute_id:
            raise ValidationError(
                {
                    "attribute_value": (
                        "The selected value must belong to this attribute."
                    )
                }
            )

    def __str__(self):
        return f"{self.variant} — {self.attribute_value}"


class ProductAuditEvent(models.Model):
    class Action(models.TextChoices):
        CREATE = "create", "Create"
        UPDATE = "update", "Update"
        SUBMIT = "submit", "Submit"
        APPROVE = "approve", "Approve"
        REJECT = "reject", "Reject"
        ARCHIVE = "archive", "Archive"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="audit_events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="product_audit_events",
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=16, choices=Action.choices)
    from_status = models.CharField(
        max_length=16,
        choices=Product.Status.choices,
        blank=True,
    )
    to_status = models.CharField(
        max_length=16,
        choices=Product.Status.choices,
        blank=True,
    )
    details = models.JSONField(default=dict)
    requested_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("product", "created_at"),
                name="prod_audit_product_time_idx",
            ),
            models.Index(
                fields=("actor", "created_at"),
                name="prod_audit_actor_time_idx",
            ),
        ]

    def __str__(self):
        return f"{self.product} — {self.action}"


class SearchSynonym(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    phrase = models.CharField(max_length=120)
    alternatives = models.JSONField(default=list)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("phrase",)
        constraints = [
            models.UniqueConstraint(
                Lower("phrase"),
                name="prod_search_synonym_phrase_ci_uniq",
            )
        ]

    def clean(self):
        super().clean()
        if not isinstance(self.alternatives, list) or not self.alternatives:
            raise ValidationError({"alternatives": "Supply at least one synonym."})
        normalized = []
        for value in self.alternatives:
            if not isinstance(value, str) or not value.strip():
                raise ValidationError(
                    {"alternatives": "Every synonym must be non-empty text."}
                )
            candidate = " ".join(value.split())
            if candidate.casefold() == self.phrase.strip().casefold():
                raise ValidationError(
                    {"alternatives": "The phrase cannot repeat as a synonym."}
                )
            if candidate.casefold() not in {item.casefold() for item in normalized}:
                normalized.append(candidate)
        self.phrase = " ".join(self.phrase.split())
        self.alternatives = normalized

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.phrase


class SearchQueryEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    query = models.CharField(max_length=160, db_index=True)
    results_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("query", "created_at"),
                name="prod_search_query_time_idx",
            )
        ]

    def __str__(self):
        return self.query
