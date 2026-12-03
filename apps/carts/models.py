import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.products.models import ProductVariant
from apps.promotions.models import Coupon


class Cart(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        POS = "pos", "Point of sale"
        MERGED = "merged", "Merged"
        CONVERTED = "converted", "Converted"
        ABANDONED = "abandoned", "Abandoned"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="carts",
        null=True,
        blank=True,
    )
    guest_token_hash = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    currency = models.CharField(max_length=3, default="INR")
    coupon = models.ForeignKey(
        Coupon,
        on_delete=models.SET_NULL,
        related_name="carts",
        null=True,
        blank=True,
    )
    merged_into = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        related_name="merged_carts",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at",)
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="active")
                | Q(user__isnull=False)
                | Q(guest_token_hash__isnull=False),
                name="cart_active_has_owner",
            ),
            models.UniqueConstraint(
                fields=("user",),
                condition=Q(status="active", user__isnull=False),
                name="cart_one_active_per_user",
            ),
        ]
        indexes = [
            models.Index(
                fields=("user", "status", "updated_at"),
                name="cart_user_status_time_idx",
            )
        ]

    def __str__(self):
        return f"{self.id} - {self.status}"


class CartItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cart = models.ForeignKey(
        Cart,
        on_delete=models.CASCADE,
        related_name="items",
    )
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.PROTECT,
        related_name="cart_items",
    )
    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    saved_for_later = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("cart", "variant"),
                name="cart_item_variant_uniq",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="cart_item_quantity_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=("cart", "saved_for_later", "created_at"),
                name="cart_item_state_time_idx",
            )
        ]

    def __str__(self):
        return f"{self.variant.sku} x {self.quantity}"
