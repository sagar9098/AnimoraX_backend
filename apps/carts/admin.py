from django.contrib import admin

from .models import Cart, CartItem


class CartItemInline(admin.TabularInline):
    model = CartItem
    extra = 0
    readonly_fields = (
        "variant",
        "quantity",
        "saved_for_later",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Cart)
class CartAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "status", "currency", "coupon", "updated_at")
    list_filter = ("status", "currency")
    search_fields = ("id", "user__email")
    readonly_fields = (
        "user",
        "guest_token_hash",
        "status",
        "currency",
        "coupon",
        "merged_into",
        "created_at",
        "updated_at",
    )
    inlines = (CartItemInline,)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
