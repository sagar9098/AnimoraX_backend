import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db.models import Q

from apps.carts.models import Cart
from apps.inventory.models import Warehouse
from apps.shipping.models import ShippingQuote


class Address(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="addresses",
    )
    label = models.CharField(max_length=80, blank=True)
    recipient_name = models.CharField(max_length=150)
    mobile_number = models.CharField(max_length=20)
    address_line_1 = models.CharField(max_length=255)
    address_line_2 = models.CharField(max_length=255, blank=True)
    landmark = models.CharField(max_length=180, blank=True)
    city = models.CharField(max_length=120)
    state = models.CharField(max_length=120)
    postal_code = models.CharField(max_length=20)
    country_code = models.CharField(max_length=2, default="IN")
    is_default = models.BooleanField(default=False)
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        max_digits=10,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-is_default", "-updated_at")
        constraints = [
            models.UniqueConstraint(
                fields=("user",),
                condition=Q(is_default=True),
                name="checkout_one_default_address",
            )
        ]
        indexes = [
            models.Index(
                fields=("user", "updated_at"),
                name="checkout_address_user_idx",
            )
        ]

    def save(self, *args, **kwargs):
        self.country_code = self.country_code.upper()
        super().save(*args, **kwargs)

    def snapshot(self):
        return {
            "label": self.label,
            "recipient_name": self.recipient_name,
            "mobile_number": self.mobile_number,
            "address_line_1": self.address_line_1,
            "address_line_2": self.address_line_2,
            "landmark": self.landmark,
            "city": self.city,
            "state": self.state,
            "postal_code": self.postal_code,
            "country_code": self.country_code,
            "latitude": str(self.latitude) if self.latitude is not None else None,
            "longitude": str(self.longitude) if self.longitude is not None else None,
        }

    def __str__(self):
        return f"{self.recipient_name} - {self.postal_code}"


class CheckoutQuote(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CONSUMED = "consumed", "Consumed"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="checkout_quotes",
    )
    cart = models.ForeignKey(
        Cart,
        on_delete=models.PROTECT,
        related_name="checkout_quotes",
    )
    address = models.ForeignKey(
        Address,
        on_delete=models.PROTECT,
        related_name="checkout_quotes",
    )
    address_snapshot = models.JSONField()
    billing_address_snapshot = models.JSONField(default=dict, blank=True)
    pricing_snapshot = models.JSONField()
    currency = models.CharField(max_length=3, default="INR")
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    discount_total = models.DecimalField(max_digits=14, decimal_places=2)
    tax_total = models.DecimalField(max_digits=14, decimal_places=2)
    shipping_total = models.DecimalField(max_digits=14, decimal_places=2)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2)
    payment_method = models.CharField(max_length=32)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(subtotal__gte=0)
                & Q(discount_total__gte=0)
                & Q(tax_total__gte=0)
                & Q(shipping_total__gte=0)
                & Q(grand_total__gte=0),
                name="checkout_quote_totals_nonnegative",
            )
        ]
        indexes = [
            models.Index(
                fields=("user", "status", "expires_at"),
                name="checkout_quote_user_idx",
            )
        ]

    def __str__(self):
        return f"{self.id} - {self.grand_total} {self.currency}"


class CheckoutSellerQuote(models.Model):
    shipping_options = models.JSONField(default=list, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    checkout_quote = models.ForeignKey(
        CheckoutQuote,
        on_delete=models.CASCADE,
        related_name="seller_quotes",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="checkout_seller_quotes",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="checkout_seller_quotes",
    )
    shipping_quote = models.ForeignKey(
        ShippingQuote,
        on_delete=models.PROTECT,
        related_name="checkout_seller_quotes",
        null=True,
        blank=True,
    )
    merchandise_subtotal = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0")),),
    )
    discount_total = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0")),),
    )
    tax_total = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0")),),
    )
    shipping_total = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0")),),
    )
    grand_total = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0")),),
    )

    class Meta:
        ordering = ("seller_id",)
        constraints = [
            models.UniqueConstraint(
                fields=("checkout_quote", "seller"),
                name="checkout_quote_seller_uniq",
            )
        ]

    def __str__(self):
        return f"{self.checkout_quote_id} - {self.seller_id}"
