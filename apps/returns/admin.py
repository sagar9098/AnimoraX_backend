from django.contrib import admin

from .models import (
    ReturnEvidence,
    ReturnItem,
    ReturnReplacement,
    ReturnRequest,
    ReturnStatusHistory,
    ReversePickup,
    ReversePickupAttempt,
)


class ReturnItemInline(admin.TabularInline):
    model = ReturnItem
    extra = 0
    readonly_fields = ("order_item", "quantity", "refund_amount", "policy_snapshot")


@admin.register(ReturnRequest)
class ReturnRequestAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "order",
        "seller_order",
        "status",
        "resolution",
        "requested_at",
    )
    list_filter = ("status", "resolution")
    readonly_fields = ("requested_at", "updated_at")
    inlines = (ReturnItemInline,)


for model in (
    ReturnEvidence,
    ReturnStatusHistory,
    ReversePickup,
    ReversePickupAttempt,
    ReturnReplacement,
):
    admin.site.register(model)
