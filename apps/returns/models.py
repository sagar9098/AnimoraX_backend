import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class ReturnRequest(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        PICKUP_CREATED = "pickup_created", "Reverse pickup created"
        RECEIVED = "received", "Received"
        REFUND_PENDING = "refund_pending", "Refund pending"
        COMPLETED = "completed", "Completed"

    class Resolution(models.TextChoices):
        REFUND = "refund", "Refund"
        REPLACEMENT = "replacement", "Replacement"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="return_requests"
    )
    seller_order = models.ForeignKey(
        "orders.SellerOrder",
        on_delete=models.PROTECT,
        related_name="return_requests",
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="return_requests",
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.REQUESTED
    )
    resolution = models.CharField(max_length=16, choices=Resolution.choices)
    reason = models.CharField(max_length=120)
    customer_note = models.TextField(blank=True)
    review_note = models.TextField(blank=True)
    refund = models.ForeignKey(
        "payments.Refund",
        on_delete=models.PROTECT,
        related_name="return_requests",
        null=True,
        blank=True,
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-requested_at",)
        indexes = [
            models.Index(
                fields=("seller_order", "status", "requested_at"),
                name="return_seller_status_idx",
            ),
            models.Index(
                fields=("customer", "status", "requested_at"),
                name="return_customer_status_idx",
            ),
        ]

    def __str__(self):
        return f"{self.order.order_number} - {self.status}"


RETURN_STATUS_CHOICES = ReturnRequest.Status.choices


class ReturnItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    return_request = models.ForeignKey(
        ReturnRequest, on_delete=models.PROTECT, related_name="items"
    )
    order_item = models.ForeignKey(
        "orders.OrderItem", on_delete=models.PROTECT, related_name="return_items"
    )
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    refund_amount = models.DecimalField(max_digits=14, decimal_places=2)
    policy_snapshot = models.JSONField()

    class Meta:
        ordering = ("id",)
        constraints = [
            models.UniqueConstraint(
                fields=("return_request", "order_item"),
                name="return_request_item_uniq",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0), name="return_item_quantity_positive"
            ),
            models.CheckConstraint(
                condition=Q(refund_amount__gte=0),
                name="return_item_refund_nonnegative",
            ),
        ]


class ReturnEvidence(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    return_request = models.ForeignKey(
        ReturnRequest, on_delete=models.PROTECT, related_name="evidence"
    )
    asset = models.OneToOneField(
        "common.MediaAsset",
        on_delete=models.PROTECT,
        related_name="return_evidence",
        null=True,
        blank=True,
    )
    url = models.URLField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)


class ReturnStatusHistory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    return_request = models.ForeignKey(
        ReturnRequest, on_delete=models.PROTECT, related_name="status_history"
    )
    status = models.CharField(max_length=24, choices=ReturnRequest.Status.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="return_status_events",
        null=True,
        blank=True,
    )
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Return status history is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Return status history is immutable.")


class ReversePickup(models.Model):
    account = models.ForeignKey(
        "shipping.ShippingAccount", on_delete=models.PROTECT, null=True, blank=True
    )

    class Status(models.TextChoices):
        CREATING = "creating", "Creating"
        LABEL_READY = "label_ready", "Label ready"
        FAILED = "failed", "Failed"
        RECEIVED = "received", "Received"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    return_request = models.OneToOneField(
        ReturnRequest, on_delete=models.PROTECT, related_name="reverse_pickup"
    )
    provider = models.ForeignKey(
        "shipping.ShippingProvider",
        on_delete=models.PROTECT,
        related_name="reverse_pickups",
        null=True,
        blank=True,
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.CREATING
    )
    provider_shipment_id = models.CharField(max_length=128, blank=True)
    provider_snapshot = models.JSONField(default=dict, blank=True)
    tracking_number = models.CharField(max_length=128, blank=True)
    label_url = models.URLField(max_length=500, blank=True)
    label_format = models.CharField(max_length=16, blank=True)
    rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="INR")
    failure_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("provider", "provider_shipment_id"),
                condition=~Q(provider_shipment_id=""),
                name="return_provider_shipment_uniq",
            )
        ]


class ReversePickupAttempt(models.Model):
    class Outcome(models.TextChoices):
        UNSUPPORTED = "unsupported", "Unsupported"
        ERROR = "error", "Error"
        CREATED = "created", "Created"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reverse_pickup = models.ForeignKey(
        ReversePickup, on_delete=models.PROTECT, related_name="attempts"
    )
    provider = models.ForeignKey(
        "shipping.ShippingProvider",
        on_delete=models.PROTECT,
        related_name="reverse_pickup_attempts",
    )
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    safe_error_code = models.CharField(max_length=64, blank=True)
    selection_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Reverse pickup attempts are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Reverse pickup attempts are immutable.")


class ReturnReplacement(models.Model):
    class Status(models.TextChoices):
        COMPLETED = "completed", "Completed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    return_request = models.OneToOneField(
        ReturnRequest, on_delete=models.PROTECT, related_name="replacement"
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.COMPLETED
    )
    reference = models.CharField(max_length=48, unique=True)
    item_snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
