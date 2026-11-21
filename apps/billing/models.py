import uuid

from django.conf import settings
from django.db import models


class InvoiceSequence(models.Model):
    """Gap-free invoice numbers per seller and Indian financial year."""

    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="invoice_sequences",
    )
    financial_year = models.CharField(max_length=7)
    prefix = models.CharField(max_length=12)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("seller", "financial_year"),
                name="billing_sequence_seller_year_uniq",
            ),
            # No two sellers may share a prefix, so invoice numbers never clash.
            models.UniqueConstraint(
                fields=("prefix", "financial_year"),
                name="billing_sequence_prefix_year_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.prefix}/{self.financial_year} -> {self.last_number}"


class Invoice(models.Model):
    """A tax invoice issued by one seller for one package (seller order).

    ``data`` is an immutable snapshot of everything printed on the invoice, so
    later catalogue, address, or tax-rule edits never change an issued bill.
    """

    class Status(models.TextChoices):
        ISSUED = "issued", "Issued"
        CANCELLED = "cancelled", "Cancelled"

    class SupplyType(models.TextChoices):
        INTRA_STATE = "intra_state", "Intra-state (CGST + SGST)"
        INTER_STATE = "inter_state", "Inter-state (IGST)"
        OTHER = "other", "Outside India GST"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller_order = models.OneToOneField(
        "orders.SellerOrder", on_delete=models.PROTECT, related_name="invoice"
    )
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="invoices"
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="issued_invoices",
    )
    number = models.CharField(max_length=40, unique=True)
    financial_year = models.CharField(max_length=7)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.ISSUED
    )
    supply_type = models.CharField(max_length=12, choices=SupplyType.choices)
    place_of_supply = models.CharField(max_length=120, blank=True)
    currency = models.CharField(max_length=3, default="INR")
    taxable_total = models.DecimalField(max_digits=14, decimal_places=2)
    cgst_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    sgst_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    igst_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_total = models.DecimalField(max_digits=14, decimal_places=2)
    shipping_total = models.DecimalField(max_digits=14, decimal_places=2)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2)
    data = models.JSONField()
    issued_at = models.DateTimeField()
    cancelled_at = models.DateTimeField(null=True, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    email_attempts = models.PositiveSmallIntegerField(default=0)
    email_error = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-issued_at",)
        indexes = [
            models.Index(fields=("order", "issued_at")),
            models.Index(fields=("seller", "issued_at")),
            models.Index(fields=("emailed_at", "email_attempts")),
        ]

    def __str__(self):
        return self.number
