import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from apps.catalogue.models import Category
from apps.products.models import Product


class DiscountType(models.TextChoices):
    FIXED = "fixed", "Fixed amount"
    PERCENTAGE = "percentage", "Percentage"


class Promotion(models.Model):
    class Scope(models.TextChoices):
        ALL = "all", "All products"
        CATEGORY = "category", "Selected categories"
        PRODUCT = "product", "Selected products"
        SELLER = "seller", "Selected sellers"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    discount_type = models.CharField(
        max_length=16,
        choices=DiscountType.choices,
    )
    value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0.01")),),
    )
    scope = models.CharField(
        max_length=16,
        choices=Scope.choices,
        default=Scope.ALL,
    )
    categories = models.ManyToManyField(
        Category,
        related_name="promotions",
        blank=True,
    )
    products = models.ManyToManyField(
        Product,
        related_name="promotions",
        blank=True,
    )
    sellers = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="seller_promotions",
        blank=True,
    )
    minimum_quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=1,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    maximum_discount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0")),),
    )
    priority = models.PositiveSmallIntegerField(default=100)
    is_stackable = models.BooleanField(default=False)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("priority", "created_at")
        constraints = [
            models.CheckConstraint(
                condition=Q(value__gt=0),
                name="promo_value_positive",
            ),
            models.CheckConstraint(
                condition=Q(discount_type=DiscountType.FIXED) | Q(value__lte=100),
                name="promo_percentage_valid",
            ),
            models.CheckConstraint(
                condition=Q(starts_at__isnull=True)
                | Q(ends_at__isnull=True)
                | Q(ends_at__gte=F("starts_at")),
                name="promo_schedule_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("is_active", "starts_at", "ends_at", "priority"),
                name="promo_active_schedule_idx",
            )
        ]

    def __str__(self):
        return self.name


class Coupon(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=180)
    discount_type = models.CharField(
        max_length=16,
        choices=DiscountType.choices,
    )
    value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0.01")),),
    )
    minimum_order_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    maximum_discount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0")),),
    )
    total_usage_limit = models.PositiveIntegerField(null=True, blank=True)
    per_user_limit = models.PositiveSmallIntegerField(null=True, blank=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = [
            models.UniqueConstraint(
                Lower("code"),
                name="promo_coupon_code_ci_uniq",
            ),
            models.CheckConstraint(
                condition=Q(value__gt=0),
                name="promo_coupon_value_positive",
            ),
            models.CheckConstraint(
                condition=Q(discount_type=DiscountType.FIXED) | Q(value__lte=100),
                name="promo_coupon_percentage_valid",
            ),
            models.CheckConstraint(
                condition=Q(starts_at__isnull=True)
                | Q(ends_at__isnull=True)
                | Q(ends_at__gte=F("starts_at")),
                name="promo_coupon_schedule_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("is_active", "starts_at", "ends_at"),
                name="promo_coupon_schedule_idx",
            )
        ]

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.code


class CouponUsage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    coupon = models.ForeignKey(
        Coupon,
        on_delete=models.PROTECT,
        related_name="usages",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="coupon_usages",
    )
    order_reference = models.CharField(max_length=128, unique=True)
    discount_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0")),),
    )
    used_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-used_at",)
        indexes = [
            models.Index(
                fields=("coupon", "user", "used_at"),
                name="promo_usage_coupon_user_idx",
            )
        ]

    def __str__(self):
        return f"{self.coupon.code} - {self.order_reference}"
