import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class CommissionRule(models.Model):
    class Scope(models.TextChoices):
        GLOBAL = "global", "Global"
        SELLER = "seller", "Seller"
        CATEGORY = "category", "Category"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    scope = models.CharField(max_length=16, choices=Scope.choices)
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="commission_rules",
        null=True,
        blank=True,
    )
    category = models.ForeignKey(
        "catalogue.Category",
        on_delete=models.PROTECT,
        related_name="commission_rules",
        null=True,
        blank=True,
    )
    rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=(MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))),
    )
    priority = models.PositiveIntegerField(default=100)
    effective_from = models.DateTimeField()
    effective_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("priority", "-effective_from")
        constraints = [
            models.CheckConstraint(
                condition=Q(rate__gte=0) & Q(rate__lte=100),
                name="finance_commission_rate_valid",
            ),
            models.CheckConstraint(
                condition=Q(effective_until__isnull=True)
                | Q(effective_until__gt=models.F("effective_from")),
                name="finance_commission_window_valid",
            ),
        ]

    def clean(self):
        super().clean()
        if self.scope == self.Scope.GLOBAL and (self.seller_id or self.category_id):
            raise ValidationError("Global rules cannot target a seller or category.")
        if self.scope == self.Scope.SELLER and (not self.seller_id or self.category_id):
            raise ValidationError("Seller rules require only a seller.")
        if self.scope == self.Scope.CATEGORY and (
            not self.category_id or self.seller_id
        ):
            raise ValidationError("Category rules require only a category.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class SellerLedgerEntry(models.Model):
    class EntryType(models.TextChoices):
        SALE = "sale", "Sale"
        REFUND = "refund", "Refund"
        ADJUSTMENT = "adjustment", "Adjustment"
        PENALTY = "penalty", "Penalty"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="finance_ledger_entries",
    )
    seller_order = models.ForeignKey(
        "orders.SellerOrder",
        on_delete=models.PROTECT,
        related_name="finance_ledger_entries",
        null=True,
        blank=True,
    )
    return_request = models.ForeignKey(
        "returns.ReturnRequest",
        on_delete=models.PROTECT,
        related_name="finance_ledger_entries",
        null=True,
        blank=True,
    )
    entry_type = models.CharField(max_length=16, choices=EntryType.choices)
    idempotency_key = models.CharField(max_length=160, unique=True)
    currency = models.CharField(max_length=3, default="INR")
    gross_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0")
    )
    tax_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0")
    )
    commission_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0")
    )
    net_amount = models.DecimalField(max_digits=14, decimal_places=2)
    commission_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0")
    )
    description = models.CharField(max_length=255, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="finance_ledger_actions",
        null=True,
        blank=True,
    )
    occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("occurred_at", "created_at")
        indexes = [
            models.Index(
                fields=("seller", "occurred_at"),
                name="finance_ledger_seller_time_idx",
            ),
            models.Index(
                fields=("entry_type", "occurred_at"),
                name="finance_ledger_type_time_idx",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Seller ledger entries are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Seller ledger entries are immutable.")


class Settlement(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="settlements",
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.DRAFT
    )
    currency = models.CharField(max_length=3)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    payout_reference = models.CharField(max_length=128, blank=True)
    failure_code = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_settlements",
        null=True,
        blank=True,
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="finance_settlement_amount_positive"
            ),
            models.CheckConstraint(
                condition=Q(period_end__gte=models.F("period_start")),
                name="finance_settlement_period_valid",
            ),
        ]


SETTLEMENT_STATUS_CHOICES = Settlement.Status.choices


class SettlementLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    settlement = models.ForeignKey(
        Settlement, on_delete=models.PROTECT, related_name="lines"
    )
    ledger_entry = models.OneToOneField(
        SellerLedgerEntry,
        on_delete=models.PROTECT,
        related_name="settlement_line",
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        ordering = ("ledger_entry__occurred_at",)


class SettlementHistory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    settlement = models.ForeignKey(
        Settlement, on_delete=models.PROTECT, related_name="status_history"
    )
    status = models.CharField(max_length=16, choices=Settlement.Status.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="settlement_events",
        null=True,
        blank=True,
    )
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Settlement history is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Settlement history is immutable.")
