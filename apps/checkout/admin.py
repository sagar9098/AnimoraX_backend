from django.contrib import admin

from .models import Address, CheckoutQuote, CheckoutSellerQuote

admin.site.register(Address)


class CheckoutSellerQuoteInline(admin.TabularInline):
    model = CheckoutSellerQuote
    extra = 0
    readonly_fields = tuple(field.name for field in CheckoutSellerQuote._meta.fields)

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CheckoutQuote)
class CheckoutQuoteAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "status",
        "grand_total",
        "payment_method",
        "expires_at",
    )
    list_filter = ("status", "payment_method", "currency")
    search_fields = ("id", "user__email")
    readonly_fields = tuple(field.name for field in CheckoutQuote._meta.fields)
    inlines = (CheckoutSellerQuoteInline,)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
