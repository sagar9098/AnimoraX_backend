"""Store shipping configuration; a marketplace seller is the store boundary."""

import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q


class ShippingAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    provider = models.ForeignKey("shipping.ShippingProvider", on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    encrypted_credentials = models.BinaryField(
        default=bytes, blank=True, editable=False
    )
    credential_env_var = models.CharField(
        max_length=128, validators=[RegexValidator(r"^[A-Z][A-Z0-9_]{2,127}$")]
    )
    webhook_secret_env_var = models.CharField(
        max_length=128,
        blank=True,
        validators=[RegexValidator(r"^[A-Z][A-Z0-9_]{2,127}$")],
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        app_label = "shipping"
        constraints = [
            models.UniqueConstraint(
                fields=("seller", "provider"), name="ship_account_store_provider_uniq"
            )
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.seller_id:
            prefix = f"SHIPPING_STORE_{self.seller_id.hex.upper()}_"
            for field in ("credential_env_var", "webhook_secret_env_var"):
                value = getattr(self, field)
                if value and not value.startswith(prefix):
                    raise ValidationError(
                        {field: f"Use this store's credential namespace: {prefix}"}
                    )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class ShippingZone(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    countries = models.JSONField(default=list)
    postal_codes = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        app_label = "shipping"

    def clean(self):
        if (
            not isinstance(self.countries, list)
            or not self.countries
            or any(
                not isinstance(c, str) or len(c) != 2 or not c.isalpha()
                for c in self.countries
            )
        ):
            raise ValidationError(
                {"countries": "Provide a nonempty list of two-letter country codes."}
            )
        if not isinstance(self.postal_codes, list) or any(
            not isinstance(p, str) or not p.strip() for p in self.postal_codes
        ):
            raise ValidationError({"postal_codes": "Provide a list of postal codes."})

    def matches(self, destination):
        return destination.get("country_code", "").upper() in [
            c.upper() for c in self.countries
        ] and (
            not self.postal_codes
            or destination.get("postal_code", "").casefold()
            in [p.casefold() for p in self.postal_codes]
        )

    def __str__(self):
        return self.name


class ShippingMethod(models.Model):
    class Kind(models.TextChoices):
        LIVE = "live", "Live carrier rate"
        FLAT = "flat", "Flat rate"
        FREE = "free", "Free shipping"
        CATEGORY = "category", "Category shipping rates"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    zone = models.ForeignKey(ShippingZone, on_delete=models.PROTECT)
    provider = models.ForeignKey("shipping.ShippingProvider", on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    service_code = models.CharField(max_length=64, blank=True)
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.LIVE)
    currency = models.CharField(
        max_length=3, default="INR", validators=[RegexValidator(r"^[A-Z]{3}$")]
    )
    minimum_order = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    priority = models.PositiveSmallIntegerField(default=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        app_label = "shipping"
        ordering = ("priority", "name")

    def clean(self):
        if self.zone_id and self.zone.seller_id != self.seller_id:
            raise ValidationError({"zone": "The zone must belong to this store."})

    def __str__(self):
        return self.name


class ShippingRate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    method = models.ForeignKey(
        ShippingMethod, on_delete=models.CASCADE, related_name="rates"
    )
    minimum_weight = models.DecimalField(
        max_digits=12, decimal_places=3, default=0, validators=[MinValueValidator(0)]
    )
    maximum_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(0)]
    )
    per_kg = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        app_label = "shipping"
        ordering = ("-minimum_weight", "id")
        constraints = [
            models.CheckConstraint(
                condition=Q(maximum_weight__isnull=True)
                | Q(maximum_weight__gte=models.F("minimum_weight")),
                name="ship_rate_weight_valid",
            )
        ]


class ShipmentItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shipment = models.ForeignKey(
        "shipping.Shipment", on_delete=models.PROTECT, related_name="shipment_items"
    )
    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.PROTECT)
    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    snapshot = models.JSONField(default=dict)

    class Meta:
        app_label = "shipping"
        constraints = [
            models.UniqueConstraint(
                fields=("shipment", "order_item"), name="ship_item_order_uniq"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0), name="ship_item_qty_positive"
            ),
        ]


class ShippingLabel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shipment = models.ForeignKey(
        "shipping.Shipment",
        on_delete=models.PROTECT,
        related_name="labels",
        null=True,
        blank=True,
    )
    reverse_pickup = models.ForeignKey(
        "returns.ReversePickup",
        on_delete=models.PROTECT,
        related_name="labels",
        null=True,
        blank=True,
    )
    content = models.BinaryField(blank=True, default=bytes)
    external_url = models.URLField(max_length=500, blank=True)
    format = models.CharField(max_length=16, default="pdf")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "shipping"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(shipment__isnull=False, reverse_pickup__isnull=True)
                    | Q(shipment__isnull=True, reverse_pickup__isnull=False)
                ),
                name="ship_label_one_owner",
            )
        ]

    def __str__(self):
        return str(self.id)
