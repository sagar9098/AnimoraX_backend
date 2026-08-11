from django.contrib import admin

from .models import Order, OrderItem, OrderStatusHistory, SellerOrder


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = tuple(field.name for field in OrderItem._meta.fields)

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SellerOrder)
class SellerOrderAdmin(admin.ModelAdmin):
    list_display = (
        "seller_order_number",
        "seller",
        "status",
        "grand_total",
        "created_at",
    )
    list_filter = ("status",)
    search_fields = ("seller_order_number", "order__order_number", "seller__email")
    readonly_fields = tuple(field.name for field in SellerOrder._meta.fields)
    inlines = (OrderItemInline,)


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        "order_number",
        "user",
        "status",
        "grand_total",
        "placed_at",
    )
    list_filter = ("status", "payment_method", "currency")
    search_fields = ("order_number", "user__email", "idempotency_key")
    readonly_fields = tuple(field.name for field in Order._meta.fields)


@admin.register(OrderStatusHistory)
class OrderStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ("order", "seller_order", "status", "actor", "created_at")
    readonly_fields = tuple(field.name for field in OrderStatusHistory._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
