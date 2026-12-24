import uuid
from decimal import Decimal
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from apps.inventory.models import Warehouse

SENSITIVE_CONFIGURATION_TERMS = (
    "secret",
    "password",
    "credential",
    "private_key",
    "access_token",
    "api_key",
)


def _contains_sensitive_key(value):
    if isinstance(value, dict):
        return any(
            any(term in str(key).casefold() for term in SENSITIVE_CONFIGURATION_TERMS)
            or _contains_sensitive_key(nested)
            for key, nested in value.items()
        )
    if isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


class ShippingProvider(models.Model):
    class Health(models.TextChoices):
        UNKNOWN = "unknown", "Unknown"
        HEALTHY = "healthy", "Healthy"
        DEGRADED = "degraded", "Degraded"
        DOWN = "down", "Down"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=64)
    adapter_code = models.CharField(max_length=64)
    configuration = models.JSONField(default=dict, blank=True)
    encrypted_credentials = models.BinaryField(
        default=bytes, blank=True, editable=False
    )
    credential_env_var = models.CharField(
        max_length=128,
        blank=True,
        validators=(
            RegexValidator(
                r"^[A-Z][A-Z0-9_]{2,127}$",
                "Use an uppercase environment-variable name.",
            ),
        ),
    )
    webhook_secret_env_var = models.CharField(
        max_length=128,
        blank=True,
        validators=(
            RegexValidator(
                r"^[A-Z][A-Z0-9_]{2,127}$",
                "Use an uppercase environment-variable name.",
            ),
        ),
    )
    priority = models.PositiveSmallIntegerField(default=100)
    is_global_default = models.BooleanField(default=False)
    fallback_enabled = models.BooleanField(default=True)
    supports_cod = models.BooleanField(default=False)
    supports_reverse_pickup = models.BooleanField(default=False)
    maximum_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    maximum_length = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    maximum_width = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    maximum_height = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    health_status = models.CharField(
        max_length=16,
        choices=Health.choices,
        default=Health.UNKNOWN,
    )
    last_health_checked_at = models.DateTimeField(null=True, blank=True)
    last_health_error_code = models.CharField(max_length=64, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("priority", "name")
        constraints = [
            models.UniqueConstraint(
                Lower("code"),
                name="ship_provider_code_ci_uniq",
            ),
            models.UniqueConstraint(
                fields=("is_global_default",),
                condition=Q(is_global_default=True),
                name="ship_one_global_default",
            ),
        ]
        indexes = [
            models.Index(
                fields=("is_active", "health_status", "priority"),
                name="ship_provider_select_idx",
            )
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        errors = {}
        if _contains_sensitive_key(self.configuration):
            errors["configuration"] = (
                "Credential-like keys are forbidden; use environment variables."
            )
        for key in (
            "rate_endpoint",
            "health_endpoint",
            "shipment_create_endpoint",
            "shipment_cancel_endpoint",
            "tracking_endpoint",
        ):
            endpoint = self.configuration.get(key)
            if endpoint and urlparse(str(endpoint)).scheme != "https":
                errors["configuration"] = f"{key} must use HTTPS."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class ShippingProviderRule(models.Model):
    class Scope(models.TextChoices):
        POSTAL_CODE = "postal_code", "Postal code"
        CITY = "city", "City"
        STATE = "state", "State"
        COUNTRY = "country", "Country"
        WAREHOUSE = "warehouse", "Warehouse"
        SELLER = "seller", "Seller"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.ForeignKey(
        ShippingProvider,
        on_delete=models.CASCADE,
        related_name="selection_rules",
    )
    scope = models.CharField(max_length=16, choices=Scope.choices)
    location_value = models.CharField(max_length=180, blank=True)
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.CASCADE,
        related_name="shipping_provider_rules",
        null=True,
        blank=True,
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="shipping_provider_rules",
        null=True,
        blank=True,
    )
    priority = models.PositiveSmallIntegerField(default=100)
    is_default = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("priority", "created_at")
        constraints = [
            models.UniqueConstraint(
                Lower("location_value"),
                "scope",
                condition=Q(
                    is_default=True,
                    scope__in=("postal_code", "city", "state", "country"),
                ),
                name="ship_location_default_uniq",
            ),
            models.UniqueConstraint(
                fields=("warehouse",),
                condition=Q(
                    is_default=True,
                    scope="warehouse",
                    warehouse__isnull=False,
                ),
                name="ship_warehouse_default_uniq",
            ),
            models.UniqueConstraint(
                fields=("seller",),
                condition=Q(
                    is_default=True,
                    scope="seller",
                    seller__isnull=False,
                ),
                name="ship_seller_default_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("scope", "location_value", "is_active", "priority"),
                name="ship_rule_location_idx",
            )
        ]

    def clean(self):
        super().clean()
        location_scopes = {
            self.Scope.POSTAL_CODE,
            self.Scope.CITY,
            self.Scope.STATE,
            self.Scope.COUNTRY,
        }
        if self.scope in location_scopes:
            if not self.location_value or self.warehouse_id or self.seller_id:
                raise ValidationError("Location rules require only location_value.")
        elif self.scope == self.Scope.WAREHOUSE:
            if not self.warehouse_id or self.location_value or self.seller_id:
                raise ValidationError("Warehouse rules require only warehouse.")
        elif self.scope == self.Scope.SELLER:
            if not self.seller_id or self.location_value or self.warehouse_id:
                raise ValidationError("Seller rules require only seller.")

    def save(self, *args, **kwargs):
        self.location_value = self.location_value.strip().casefold()
        super().save(*args, **kwargs)

    def __str__(self):
        target = self.location_value or self.warehouse_id or self.seller_id
        return f"{self.scope}:{target} -> {self.provider.code}"


class ShippingServiceArea(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.ForeignKey(
        ShippingProvider,
        on_delete=models.CASCADE,
        related_name="service_areas",
    )
    country_code = models.CharField(max_length=2)
    state = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=120, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    supports_cod = models.BooleanField(default=False)
    supports_reverse_pickup = models.BooleanField(default=False)
    minimum_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=0,
        validators=(MinValueValidator(Decimal("0")),),
    )
    maximum_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = (
            "provider__priority",
            "country_code",
            "state",
            "city",
            "postal_code",
        )
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "provider",
                    "country_code",
                    "state",
                    "city",
                    "postal_code",
                ),
                name="ship_service_area_uniq",
            ),
            models.CheckConstraint(
                condition=Q(maximum_weight__isnull=True)
                | Q(maximum_weight__gte=models.F("minimum_weight")),
                name="ship_service_weight_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=(
                    "country_code",
                    "state",
                    "city",
                    "postal_code",
                    "is_active",
                ),
                name="ship_area_destination_idx",
            )
        ]

    def save(self, *args, **kwargs):
        self.country_code = self.country_code.upper()
        self.state = self.state.strip().casefold()
        self.city = self.city.strip().casefold()
        self.postal_code = self.postal_code.strip().casefold()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.provider.code}:{self.country_code}:{self.postal_code or '*'}"


class ShippingProviderAttempt(models.Model):
    class Kind(models.TextChoices):
        SERVICEABILITY = "serviceability", "Serviceability"
        RATE = "rate", "Rate"
        HEALTH = "health", "Health"
        SHIPMENT_CREATE = "shipment_create", "Shipment create"
        SHIPMENT_CANCEL = "shipment_cancel", "Shipment cancel"
        TRACKING = "tracking", "Tracking"

    class Outcome(models.TextChoices):
        SELECTED = "selected", "Selected"
        NOT_SERVICEABLE = "not_serviceable", "Not serviceable"
        UNHEALTHY = "unhealthy", "Unhealthy"
        UNSUPPORTED = "unsupported", "Unsupported"
        ERROR = "error", "Error"
        AVAILABLE = "available", "Available but not selected"
        CREATED = "created", "Created"
        CANCELLED = "cancelled", "Cancelled"
        TRACKED = "tracked", "Tracked"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_id = models.UUIDField(default=uuid.uuid4)
    provider = models.ForeignKey(
        ShippingProvider,
        on_delete=models.PROTECT,
        related_name="attempts",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="shipping_provider_attempts",
        null=True,
        blank=True,
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="shipping_provider_attempts",
        null=True,
        blank=True,
    )
    shipment = models.ForeignKey(
        "Shipment",
        on_delete=models.SET_NULL,
        related_name="provider_attempts",
        null=True,
        blank=True,
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    destination = models.JSONField(default=dict)
    requested_capabilities = models.JSONField(default=dict)
    rate = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    currency = models.CharField(max_length=3, blank=True)
    estimated_days = models.PositiveSmallIntegerField(null=True, blank=True)
    safe_error_code = models.CharField(max_length=64, blank=True)
    selection_reason = models.CharField(max_length=255, blank=True)
    duration_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(
                fields=("request_id", "created_at"),
                name="ship_attempt_request_idx",
            ),
            models.Index(
                fields=("provider", "kind", "created_at"),
                name="ship_attempt_provider_idx",
            ),
        ]

    def __str__(self):
        return f"{self.provider.code} - {self.outcome}"

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Shipping provider attempts are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Shipping provider attempts are immutable.")


class ShippingQuote(models.Model):
    service_code = models.CharField(max_length=64, blank=True)
    account = models.ForeignKey(
        "ShippingAccount", on_delete=models.PROTECT, null=True, blank=True
    )
    method = models.ForeignKey(
        "ShippingMethod", on_delete=models.PROTECT, null=True, blank=True
    )
    package_snapshot = models.JSONField(default=dict, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_id = models.UUIDField()
    provider = models.ForeignKey(
        ShippingProvider,
        on_delete=models.PROTECT,
        related_name="quotes",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="shipping_quotes",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="shipping_quotes",
    )
    destination = models.JSONField()
    rate = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="INR")
    estimated_days = models.PositiveSmallIntegerField(null=True, blank=True)
    supports_cod = models.BooleanField(default=False)
    selection_reason = models.CharField(max_length=255)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("rate", "created_at")
        indexes = [
            models.Index(
                fields=("seller", "expires_at"),
                name="ship_quote_seller_expiry_idx",
            )
        ]

    def __str__(self):
        return f"{self.provider.code} {self.rate} {self.currency}"

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Shipping quotes are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Shipping quotes are immutable.")


class ShippingPlatformSettings(models.Model):
    class Strategy(models.TextChoices):
        PRIORITY = "priority", "Provider priority"
        LOWEST_RATE = "lowest_rate", "Lowest rate"
        FASTEST = "fastest", "Fastest delivery"

    singleton_key = models.PositiveSmallIntegerField(
        primary_key=True,
        default=1,
        editable=False,
    )
    fallback_strategy = models.CharField(
        max_length=16,
        choices=Strategy.choices,
        default=Strategy.PRIORITY,
    )
    quote_ttl_minutes = models.PositiveSmallIntegerField(default=15)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "shipping platform settings"
        constraints = [
            models.CheckConstraint(
                condition=Q(singleton_key=1),
                name="ship_settings_singleton",
            ),
            models.CheckConstraint(
                condition=Q(quote_ttl_minutes__gte=1) & Q(quote_ttl_minutes__lte=120),
                name="ship_quote_ttl_valid",
            ),
        ]

    def save(self, *args, **kwargs):
        self.singleton_key = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return "Shipping platform settings"


class Shipment(models.Model):
    account = models.ForeignKey(
        "ShippingAccount", on_delete=models.PROTECT, null=True, blank=True
    )
    package_snapshot = models.JSONField(default=dict, blank=True)
    customs = models.JSONField(default=dict, blank=True)

    class Status(models.TextChoices):
        CREATING = "creating", "Creating"
        CREATED = "created", "Created"
        LABEL_READY = "label_ready", "Label ready"
        PICKED_UP = "picked_up", "Picked up"
        IN_TRANSIT = "in_transit", "In transit"
        OUT_FOR_DELIVERY = "out_for_delivery", "Out for delivery"
        DELIVERED = "delivered", "Delivered"
        DELIVERY_FAILED = "delivery_failed", "Delivery failed"
        CANCELLED = "cancelled", "Cancelled"
        FAILED = "failed", "Creation failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller_order = models.ForeignKey(
        "orders.SellerOrder",
        on_delete=models.PROTECT,
        related_name="shipments",
    )
    provider = models.ForeignKey(
        ShippingProvider,
        on_delete=models.PROTECT,
        related_name="shipments",
        null=True,
        blank=True,
    )
    source_quote = models.ForeignKey(
        ShippingQuote,
        on_delete=models.PROTECT,
        related_name="shipments",
        null=True,
        blank=True,
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.CREATING,
    )
    provider_shipment_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
    )
    tracking_number = models.CharField(max_length=128, blank=True, db_index=True)
    provider_snapshot = models.JSONField(default=dict, blank=True)
    provider_rate = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    selection_reason = models.CharField(max_length=255, blank=True)
    failure_code = models.CharField(max_length=64, blank=True)
    label_url = models.URLField(max_length=500, blank=True)
    label_format = models.CharField(max_length=16, blank=True)
    estimated_delivery_at = models.DateTimeField(null=True, blank=True)
    last_tracking_sync_at = models.DateTimeField(null=True, blank=True)
    last_tracking_event_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    delivery_verification_required = models.BooleanField(default=False)
    delivery_verified_at = models.DateTimeField(null=True, blank=True)
    delivery_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="verified_deliveries",
        null=True,
        blank=True,
    )
    delivery_code_hash = models.CharField(max_length=128, blank=True)
    delivery_code_expires_at = models.DateTimeField(null=True, blank=True)
    delivery_code_issued_at = models.DateTimeField(null=True, blank=True)
    delivery_code_attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("seller_order",),
                condition=~Q(status="cancelled"),
                name="ship_one_open_per_seller_order",
            ),
            models.UniqueConstraint(
                fields=("provider", "provider_shipment_id"),
                condition=~Q(provider_shipment_id=""),
                name="ship_provider_shipment_uniq",
            ),
            models.UniqueConstraint(
                fields=("provider", "tracking_number"),
                condition=~Q(tracking_number=""),
                name="ship_provider_tracking_uniq",
            ),
            models.CheckConstraint(
                condition=Q(provider_rate__isnull=True) | Q(provider_rate__gte=0),
                name="ship_provider_rate_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=("status", "updated_at"),
                name="shipment_status_time_idx",
            )
        ]

    def __str__(self):
        return self.tracking_number or str(self.id)


SHIPMENT_STATUS_CHOICES = Shipment.Status.choices


class ShipmentTrackingEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shipment = models.ForeignKey(
        Shipment,
        on_delete=models.PROTECT,
        related_name="tracking_events",
    )
    provider_event_id = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=24, choices=Shipment.Status.choices)
    occurred_at = models.DateTimeField()
    location = models.CharField(max_length=255, blank=True)
    description = models.CharField(max_length=500, blank=True)
    payload_digest = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("occurred_at", "created_at")
        constraints = [
            models.UniqueConstraint(
                fields=("shipment", "provider_event_id"),
                condition=~Q(provider_event_id=""),
                name="ship_tracking_event_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("shipment", "occurred_at"),
                name="ship_tracking_time_idx",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Shipment tracking events are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Shipment tracking events are immutable.")

    def __str__(self):
        return f"{self.shipment_id} - {self.status}"


class ShippingWebhookEvent(models.Model):
    account = models.ForeignKey(
        "ShippingAccount", on_delete=models.PROTECT, null=True, blank=True
    )

    class Status(models.TextChoices):
        RECEIVED = "received", "Received"
        PROCESSED = "processed", "Processed"
        IGNORED = "ignored", "Ignored"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.ForeignKey(
        ShippingProvider,
        on_delete=models.PROTECT,
        related_name="webhook_events",
    )
    event_id = models.CharField(max_length=128)
    event_type = models.CharField(max_length=80)
    payload_digest = models.CharField(max_length=64)
    signature_verified = models.BooleanField(default=False)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.RECEIVED,
    )
    provider_shipment_id = models.CharField(max_length=128, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("provider", "event_id"),
                name="ship_webhook_event_uniq",
                condition=Q(account__isnull=True),
            ),
            models.UniqueConstraint(
                fields=("account", "event_id"),
                condition=Q(account__isnull=False),
                name="ship_account_webhook_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("provider", "status", "created_at"),
                name="ship_webhook_status_idx",
            )
        ]

    def __str__(self):
        return f"{self.provider.code} - {self.event_type}"


from .commerce_models import (  # noqa: E402,F401
    ShipmentItem,
    ShippingAccount,
    ShippingLabel,
    ShippingMethod,
    ShippingRate,
    ShippingZone,
)
