from django.contrib import admin

from .models import (
    Shipment,
    ShipmentTrackingEvent,
    ShippingPlatformSettings,
    ShippingProvider,
    ShippingProviderAttempt,
    ShippingProviderRule,
    ShippingQuote,
    ShippingServiceArea,
    ShippingWebhookEvent,
)


@admin.register(ShippingProvider)
class ShippingProviderAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "adapter_code",
        "priority",
        "health_status",
        "is_global_default",
        "is_active",
    )
    list_filter = (
        "health_status",
        "is_global_default",
        "fallback_enabled",
        "is_active",
    )
    search_fields = ("name", "code", "adapter_code")


admin.site.register(ShippingProviderRule)
admin.site.register(ShippingServiceArea)
admin.site.register(ShippingPlatformSettings)


class ReadOnlyShippingHistoryAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(ShippingProviderAttempt, ReadOnlyShippingHistoryAdmin)
admin.site.register(ShippingQuote, ReadOnlyShippingHistoryAdmin)
admin.site.register(Shipment)
admin.site.register(ShipmentTrackingEvent, ReadOnlyShippingHistoryAdmin)
admin.site.register(ShippingWebhookEvent, ReadOnlyShippingHistoryAdmin)
