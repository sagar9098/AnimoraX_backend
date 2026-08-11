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


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = (
        "code",
        "name",
        "discount_type",
        "value",
        "minimum_order_amount",
        "is_active",
    )
    list_filter = ("discount_type", "is_active")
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
