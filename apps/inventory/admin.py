from django.contrib import admin

from .models import (
    Inventory,
    InventoryReservation,
    InventoryTransaction,
    Warehouse,
)


@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "seller",
        "city",
        "is_default",
        "is_active",
    )
    list_filter = ("is_default", "is_active", "country_code")
    search_fields = ("name", "code", "seller__email", "city", "postal_code")


class ReadOnlyInventoryAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Inventory)
class InventoryAdmin(ReadOnlyInventoryAdmin):
    list_display = (
        "variant",
        "warehouse",
        "on_hand_quantity",
        "reserved_quantity",
        "available_quantity",
        "low_stock_threshold",
    )
    list_filter = ("warehouse", "allow_backorder")
    search_fields = ("variant__sku", "variant__product__name", "warehouse__code")


@admin.register(InventoryReservation)
class InventoryReservationAdmin(ReadOnlyInventoryAdmin):
    list_display = (
        "idempotency_key",
        "inventory",
        "quantity",
        "status",
        "expires_at",
        "created_at",
    )
    list_filter = ("status",)
    search_fields = ("idempotency_key", "reference_id", "inventory__variant__sku")


@admin.register(InventoryTransaction)
class InventoryTransactionAdmin(ReadOnlyInventoryAdmin):
    list_display = (
        "inventory",
        "transaction_type",
        "on_hand_delta",
        "reserved_delta",
        "actor",
        "created_at",
    )
    list_filter = ("transaction_type",)
    search_fields = (
        "inventory__variant__sku",
        "inventory__warehouse__code",
        "reference",
        "idempotency_key",
    )
