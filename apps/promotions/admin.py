from django import forms
from django.contrib import admin

from .models import Coupon, CouponUsage, Promotion


@admin.register(Promotion)
class PromotionAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "discount_type",
        "value",
        "scope",
        "priority",
        "is_stackable",
        "is_active",
    )
    list_filter = ("discount_type", "scope", "is_stackable", "is_active")
    search_fields = ("name",)
    filter_horizontal = ("categories", "products", "sellers")


class CouponAdminForm(forms.ModelForm):
    class Meta:
        model = Coupon
        fields = "__all__"

    def clean(self):
        data = super().clean()
        if data.get("product_scope") == Coupon.ProductScope.SELECTED:
            products = data.get("products")
            if data.get("applies_to") != "merchandise":
                self.add_error(
                    "product_scope", "Selected products require a merchandise coupon."
                )
            if not products:
                self.add_error("products", "Select at least one product.")
            seller = data.get("seller")
            if seller and products and any(p.seller_id != seller.pk for p in products):
                self.add_error(
                    "products", "Choose products owned by the issuing seller only."
                )
        return data


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    form = CouponAdminForm
    filter_horizontal = ("products",)
    list_display = (
        "code",
        "name",
        "discount_type",
        "value",
        "minimum_order_amount",
        "is_active",
    )
    list_filter = ("discount_type", "product_scope", "is_active")
    search_fields = ("code", "name")


@admin.register(CouponUsage)
class CouponUsageAdmin(admin.ModelAdmin):
    list_display = (
        "coupon",
        "user",
        "order_reference",
        "discount_amount",
        "used_at",
    )
    search_fields = ("coupon__code", "user__email", "order_reference")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
