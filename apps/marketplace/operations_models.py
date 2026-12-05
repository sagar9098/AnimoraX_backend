from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from .models import Record


class CategoryShippingRate(Record):
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    category = models.ForeignKey("catalogue.Category", on_delete=models.PROTECT)
    currency = models.CharField(max_length=3)
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(0)]
    )
    multiply_quantity = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("created_at", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("seller", "category", "currency"),
                name="shipping_category_store_currency_unique",
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=0), name="shipping_category_amount_nonnegative"
            ),
        ]

    def __str__(self):
        return f"{self.seller_id}: {self.category_id}"


class DeliveryEstimateChange(Record):
    shipment = models.ForeignKey(
        "shipping.Shipment", on_delete=models.PROTECT, related_name="estimate_changes"
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    previous_estimate = models.DateTimeField(null=True)
    estimated_delivery_at = models.DateTimeField()
    reason = models.CharField(max_length=500)
    idempotency_key = models.CharField(max_length=128, unique=True)

    class Meta:
        ordering = ("created_at",)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("Delivery estimate history is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Delivery estimate history is immutable.")

    def __str__(self):
        return f"Estimate change {self.shipment_id}"


class AnalyticsIntegration(Record):
    name = models.CharField(max_length=100)
    provider = models.CharField(
        max_length=12,
        choices=(
            ("ga4", "Google Analytics 4"),
            ("meta", "Meta Pixel"),
            ("clarity", "Microsoft Clarity"),
        ),
    )
    tracking_id = models.CharField(max_length=50)
    is_active = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("provider", "tracking_id"), name="analytics_provider_id_unique"
            )
        ]

    def __str__(self):
        return self.name


class ErrorRoute(Record):
    path = models.CharField(max_length=500, unique=True)
    hit_count = models.PositiveIntegerField(default=0)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    redirect_to = models.CharField(max_length=500, blank=True)
    status_code = models.PositiveSmallIntegerField(
        choices=(
            (301, "Permanent"),
            (302, "Temporary"),
            (307, "Temporary, preserve method"),
            (308, "Permanent, preserve method"),
        ),
        default=301,
    )
    is_active = models.BooleanField(default=False)

    def __str__(self):
        return self.path


class DeliveryProfile(Record):
    staff = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="delivery_profile",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="delivery_staff_profiles",
    )
    identity_type = models.CharField(max_length=60, blank=True)
    identity_number = models.CharField(max_length=100, blank=True)
    identity_asset = models.ForeignKey(
        "common.MediaAsset", on_delete=models.PROTECT, null=True, blank=True
    )
    address = models.CharField(max_length=500, blank=True)
    bank_name = models.CharField(max_length=150, blank=True)
    account_holder = models.CharField(max_length=150, blank=True)
    account_number = models.CharField(max_length=100, blank=True)
    branch = models.CharField(max_length=150, blank=True)
    is_online = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return str(self.staff_id)


class DeliveryLocation(Record):
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    assignment = models.ForeignKey(
        "marketplace.DeliveryAssignment",
        on_delete=models.PROTECT,
        related_name="locations",
    )
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        max_digits=10,
        decimal_places=6,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    description = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return str(self.assignment_id)


class EmergencyContact(Record):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=150)
    phone = models.CharField(
        max_length=20, validators=[RegexValidator(r"^\+[1-9]\d{7,14}$")]
    )
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class OrderRevision(Record):
    original_order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="replacement_revision"
    )
    replacement_order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="source_revision"
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.CharField(max_length=500)
    amount_difference = models.DecimalField(max_digits=14, decimal_places=2)
    snapshot = models.JSONField()
    request_items = models.JSONField()
    idempotency_key = models.CharField(max_length=100, unique=True)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("Order revisions are immutable.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.original_order_id} → {self.replacement_order_id}"


class PaidOrderRevision(Record):
    maximum_additional_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    settlement_mode = models.CharField(
        max_length=24,
        choices=(
            ("original_refund", "Original-method refund and repurchase"),
            ("wallet_difference", "Difference via customer wallet"),
        ),
        default="original_refund",
    )
    original_order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="paid_revision_request"
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="paid_revisions_requested",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="paid_revisions_reviewed",
    )
    items = models.JSONField()
    reason = models.CharField(max_length=500)
    original_status = models.CharField(max_length=24)
    status = models.CharField(
        max_length=24,
        choices=(
            ("requested", "Requested"),
            ("refund_requested", "Refund requested"),
            ("refund_pending", "Refund pending"),
            ("manual_review", "Manual payment review required"),
            ("replacement_ready", "Replacement ready"),
            ("rejected", "Rejected"),
        ),
        default="requested",
    )
    refund = models.OneToOneField(
        "payments.Refund", on_delete=models.PROTECT, null=True, blank=True
    )
    revision = models.OneToOneField(
        OrderRevision, on_delete=models.PROTECT, null=True, blank=True
    )
    note = models.CharField(max_length=500, blank=True)
    idempotency_key = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return f"{self.original_order_id}: {self.status}"


class OrderReduction(Record):
    payment_deadline = models.DateTimeField(null=True, blank=True)
    stock_released_at = models.DateTimeField(null=True, blank=True)

    stock_holds = models.JSONField(default=list, blank=True)
    wallet_entry = models.OneToOneField(
        "marketplace.WalletEntry", on_delete=models.PROTECT, null=True, blank=True
    )
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="reductions"
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="order_reductions_requested",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order_reductions_reviewed",
    )
    reason = models.CharField(max_length=500)
    status = models.CharField(
        max_length=20,
        choices=(
            ("requested", "Requested"),
            ("refunding", "Refund in progress"),
            ("awaiting_payment", "Awaiting additional gateway payment"),
            ("expired", "Payment deadline expired"),
            ("refund_pending", "Awaiting provider"),
            ("manual_review", "Provider review required"),
            ("completed", "Completed"),
            ("rejected", "Rejected"),
        ),
        default="requested",
    )
    before_snapshot = models.JSONField()
    proposed = models.JSONField()
    refund_amount = models.DecimalField(max_digits=14, decimal_places=2)
    refund = models.OneToOneField(
        "payments.Refund", on_delete=models.PROTECT, null=True, blank=True
    )
    note = models.CharField(max_length=500, blank=True)
    idempotency_key = models.CharField(max_length=100, unique=True)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = (
                "order_id",
                "requested_by_id",
                "reason",
                "before_snapshot",
                "proposed",
                "refund_amount",
                "idempotency_key",
            )
            original = type(self).objects.filter(pk=self.pk).values(*fields).first()
            if original and any(
                original[field] != getattr(self, field) for field in fields
            ):
                raise TypeError(
                    "Order-change consent and financial snapshots are immutable."
                )
        return super().save(*args, **kwargs)


class OrderExtraCharge(Record):
    captured_at = models.DateTimeField(null=True, blank=True, editable=False)
    change = models.OneToOneField(
        OrderReduction, on_delete=models.PROTECT, related_name="gateway_charge"
    )
    provider = models.ForeignKey("payments.PaymentProvider", on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(
        max_length=16,
        choices=(
            ("initializing", "Initializing"),
            ("created", "Created"),
            ("captured", "Captured"),
            ("unknown", "Needs provider review"),
            ("expired", "Checkout expired"),
        ),
        default="initializing",
    )
    provider_order_id = models.CharField(max_length=128, blank=True)
    provider_payment_id = models.CharField(max_length=128, blank=True)
    checkout_url = models.URLField(max_length=2048, blank=True)
    refunded_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = (
                type(self)
                .objects.filter(pk=self.pk)
                .values(
                    "change_id",
                    "provider_id",
                    "amount",
                    "currency",
                    "provider_order_id",
                    "provider_payment_id",
                )
                .first()
            )
            if old and (
                any(
                    old[field] != getattr(self, field)
                    for field in ("change_id", "provider_id", "amount", "currency")
                )
                or any(
                    old[field] and old[field] != getattr(self, field)
                    for field in ("provider_order_id", "provider_payment_id")
                )
            ):
                raise TypeError(
                    "Additional gateway receipt identities and amounts are immutable."
                )
        return super().save(*args, **kwargs)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0)
                & Q(refunded_amount__gte=0)
                & Q(refunded_amount__lte=models.F("amount")),
                name="extra_charge_amounts_valid",
            ),
            models.UniqueConstraint(
                fields=("provider", "provider_order_id"),
                condition=~Q(provider_order_id=""),
                name="extra_gateway_order_unique",
            ),
            models.UniqueConstraint(
                fields=("provider", "provider_payment_id"),
                condition=~Q(provider_payment_id=""),
                name="extra_gateway_capture_unique",
            ),
        ]


class OrderEditCollection(Record):
    change = models.OneToOneField(
        OrderReduction, on_delete=models.PROTECT, related_name="collection"
    )
    method = models.CharField(
        max_length=12,
        choices=(("cod", "Cash on delivery"), ("offline", "Offline payment")),
    )
    status = models.CharField(
        max_length=16,
        default="pending",
        choices=(
            ("pending", "Pending"),
            ("collected", "Collected"),
            ("refund_pending", "Refund reconciliation"),
            ("refunded", "Refunded"),
        ),
    )
    offline_method = models.ForeignKey(
        "marketplace.OfflinePaymentMethod",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    payment_details = models.JSONField(default=dict, blank=True)
    method_snapshot = models.JSONField(default=dict, blank=True)
    reference = models.CharField(max_length=128, blank=True)
    collected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    collected_at = models.DateTimeField(null=True, blank=True)


class OrderRefundPart(Record):
    refund = models.ForeignKey(
        "payments.Refund", on_delete=models.PROTECT, related_name="gateway_parts"
    )
    charge = models.ForeignKey(
        OrderExtraCharge, on_delete=models.PROTECT, null=True, blank=True
    )
    provider = models.ForeignKey("payments.PaymentProvider", on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    status = models.CharField(
        max_length=16,
        choices=(("pending", "Pending"), ("processed", "Processed")),
        default="pending",
    )
    provider_refund_id = models.CharField(max_length=128, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="extra_refund_part_positive"
            ),
            models.UniqueConstraint(
                fields=("provider", "provider_refund_id"),
                condition=~Q(provider_refund_id=""),
                name="extra_gateway_refund_unique",
            ),
        ]
