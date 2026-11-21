from django.contrib import admin

from .models import Invoice, InvoiceSequence


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = (
        "number",
        "status",
        "order",
        "seller",
        "grand_total",
        "issued_at",
        "emailed_at",
    )
    list_filter = ("status", "supply_type", "financial_year")
    search_fields = ("number", "order__order_number", "seller__email")
    readonly_fields = [field.name for field in Invoice._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        # Issued invoices are legal records; cancel instead of deleting.
        return False


@admin.register(InvoiceSequence)
class InvoiceSequenceAdmin(admin.ModelAdmin):
    list_display = ("seller", "financial_year", "prefix", "last_number")
    readonly_fields = ("last_number",)
