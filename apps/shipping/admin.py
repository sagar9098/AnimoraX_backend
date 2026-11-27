from django.contrib import admin

from .commerce_models import (
    ShipmentItem,
    ShippingAccount,
    ShippingLabel,
    ShippingMethod,
    ShippingRate,
    ShippingZone,
)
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

admin.site.register(ShippingAccount)
admin.site.register(ShippingZone)
admin.site.register(ShippingMethod)
admin.site.register(ShippingRate)
admin.site.register(ShipmentItem)


@admin.register(ShippingLabel)
class ShippingLabelAdmin(admin.ModelAdmin):
    exclude = ("content",)
    readonly_fields = ("shipment", "reverse_pickup", "external_url", "format")

    def has_add_permission(self, request):
        return False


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
