import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from apps.products.models import ProductVariant


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Warehouse(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="warehouses",
    )
    name = models.CharField(max_length=150)
    code = models.SlugField(max_length=80)
    address_line_1 = models.CharField(max_length=255)
    address_line_2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=120)
    state = models.CharField(max_length=120)
    postal_code = models.CharField(max_length=20)
    country_code = models.CharField(max_length=2)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("-is_default", "name")
        constraints = [
            models.UniqueConstraint(
                F("seller"),
                Lower("code"),
                name="inv_seller_wh_code_ci_uniq",
            ),
            models.UniqueConstraint(
                fields=("seller",),
                condition=Q(is_default=True),
                name="inv_one_default_warehouse",
            ),
        ]
        indexes = [
            models.Index(
                fields=("seller", "is_active"),
                name="inv_wh_seller_active_idx",
            )
        ]

    def save(self, *args, **kwargs):
        self.country_code = self.country_code.upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})"


class Inventory(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_balances",
    )
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.PROTECT,
        related_name="inventory_balances",
    )
    on_hand_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    reserved_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    damaged_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    returned_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    in_transit_quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    low_stock_threshold = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    allow_backorder = models.BooleanField(default=False)

    class Meta:
        verbose_name_plural = "inventory"
        ordering = ("warehouse__name", "variant__sku")
        constraints = [
            models.UniqueConstraint(
                fields=("warehouse", "variant"),
                name="inv_warehouse_variant_uniq",
            ),
            models.CheckConstraint(
                condition=Q(on_hand_quantity__gte=0)
                & Q(reserved_quantity__gte=0)
                & Q(damaged_quantity__gte=0)
                & Q(returned_quantity__gte=0)
                & Q(in_transit_quantity__gte=0)
                & Q(low_stock_threshold__gte=0),
                name="inv_balances_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(allow_backorder=True)
                | Q(reserved_quantity__lte=F("on_hand_quantity")),
                name="inv_reserved_within_stock",
            ),
        ]
        indexes = [
            models.Index(
                fields=("warehouse", "variant"),
                name="inv_wh_variant_idx",
            ),
            models.Index(
                fields=("variant",),
                name="inv_variant_idx",
            ),
        ]

    @property
    def available_quantity(self):
        return self.on_hand_quantity - self.reserved_quantity

    @property
    def is_low_stock(self):
        return self.available_quantity <= self.low_stock_threshold

    def __str__(self):
        return f"{self.variant.sku} at {self.warehouse.code}"


class InventoryReservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        RELEASED = "released", "Released"
        CONSUMED = "consumed", "Consumed"
        EXPIRED = "expired", "Expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    inventory = models.ForeignKey(
        Inventory,
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    quantity = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    reference_type = models.CharField(max_length=64, blank=True)
    reference_id = models.CharField(max_length=128, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="inv_reservation_qty_positive",
            )
        ]
        indexes = [
            models.Index(
                fields=("inventory", "status", "created_at"),
                name="inv_res_inventory_status_idx",
            ),
            models.Index(
                fields=("status", "expires_at"),
                name="inv_res_status_expiry_idx",
            ),
        ]

    def __str__(self):
        return f"{self.idempotency_key} - {self.status}"


class InventoryTransaction(models.Model):
    class Type(models.TextChoices):
        ADJUSTMENT = "adjustment", "Adjustment"
        RESERVATION = "reservation", "Reservation"
        RELEASE = "release", "Release"
        CONSUMPTION = "consumption", "Consumption"
        DAMAGE = "damage", "Damage"
        RETURN = "return", "Return"
        TRANSIT = "transit", "Transit"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    inventory = models.ForeignKey(
        Inventory,
        on_delete=models.PROTECT,
        related_name="transactions",
    )
    reservation = models.ForeignKey(
        InventoryReservation,
        on_delete=models.PROTECT,
        related_name="transactions",
        null=True,
        blank=True,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="inventory_transactions",
        null=True,
        blank=True,
    )
    transaction_type = models.CharField(max_length=16, choices=Type.choices)
    on_hand_delta = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
    )
    reserved_delta = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
    )
    damaged_delta = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
    )
    returned_delta = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
    )
    in_transit_delta = models.DecimalField(
        max_digits=15,
        decimal_places=3,
        default=0,
    )
    on_hand_after = models.DecimalField(max_digits=15, decimal_places=3)
    reserved_after = models.DecimalField(max_digits=15, decimal_places=3)
    damaged_after = models.DecimalField(max_digits=15, decimal_places=3)
    returned_after = models.DecimalField(max_digits=15, decimal_places=3)
    in_transit_after = models.DecimalField(max_digits=15, decimal_places=3)
    reference = models.CharField(max_length=255, blank=True)
    note = models.TextField(blank=True)
    idempotency_key = models.CharField(
        max_length=128,
        unique=True,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("inventory", "created_at"),
                name="inv_tx_inventory_time_idx",
            ),
            models.Index(
                fields=("transaction_type", "created_at"),
                name="inv_tx_type_time_idx",
            ),
        ]

    def __str__(self):
        return f"{self.inventory} - {self.transaction_type}"

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Inventory transactions are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Inventory transactions are immutable.")
