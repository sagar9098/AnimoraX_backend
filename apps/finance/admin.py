from django.contrib import admin

from .models import (
    CommissionRule,
    SellerLedgerEntry,
    Settlement,
    SettlementHistory,
    SettlementLine,
)


@admin.register(CommissionRule)
class CommissionRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "scope", "rate", "priority", "is_active")
    list_filter = ("scope", "is_active")


@admin.register(SellerLedgerEntry)
class SellerLedgerEntryAdmin(admin.ModelAdmin):
    list_display = ("seller", "entry_type", "net_amount", "currency", "occurred_at")
    list_filter = ("entry_type", "currency")
    readonly_fields = tuple(field.name for field in SellerLedgerEntry._meta.fields)


@admin.register(Settlement)
class SettlementAdmin(admin.ModelAdmin):
    list_display = ("seller", "amount", "currency", "status", "period_end")
    list_filter = ("status", "currency")


admin.site.register(SettlementLine)
admin.site.register(SettlementHistory)
