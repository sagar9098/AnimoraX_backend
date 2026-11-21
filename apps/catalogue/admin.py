from django.contrib import admin

from .models import (
    Attribute,
    AttributeValue,
    Brand,
    CatalogueAuditEvent,
    Category,
    CategoryAttribute,
    ReturnPolicy,
    TaxCategory,
    TaxRule,
    Unit,
)


class AttributeValueInline(admin.TabularInline):
    model = AttributeValue
    extra = 0


class CategoryAttributeInline(admin.TabularInline):
    model = CategoryAttribute
    extra = 0
    autocomplete_fields = ("attribute", "unit")


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "parent",
        "is_active",
        "sort_order",
        "commission_rate",
    )
    list_filter = ("is_active", "tax_category", "return_policy")
    search_fields = ("name", "slug", "description")
    ordering = ("parent__name", "sort_order", "name")
    prepopulated_fields = {"slug": ("name",)}
    autocomplete_fields = ("parent", "tax_category", "return_policy")
    inlines = (CategoryAttributeInline,)


@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "sort_order")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")
    ordering = ("sort_order", "name")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Unit)
class UnitAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "symbol",
        "unit_type",
        "allows_decimal",
        "is_active",
    )
    list_filter = ("unit_type", "allows_decimal", "is_active")
    search_fields = ("name", "code", "symbol")
    ordering = ("unit_type", "name")


@admin.register(Attribute)
class AttributeAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "data_type", "is_active")
    list_filter = ("data_type", "is_active")
    search_fields = ("name", "code")
    ordering = ("name",)
    inlines = (AttributeValueInline,)


@admin.register(TaxCategory)
class TaxCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "rate", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "code")


@admin.register(ReturnPolicy)
class ReturnPolicyAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "return_window_days",
        "refund_allowed",
        "replacement_allowed",
        "is_active",
    )
    list_filter = ("is_active", "refund_allowed", "replacement_allowed")
    search_fields = ("name", "code")


@admin.register(CatalogueAuditEvent)
class CatalogueAuditEventAdmin(admin.ModelAdmin):
    list_display = (
        "entity_type",
        "entity_label",
        "action",
        "actor",
        "requested_ip",
        "created_at",
    )
    list_filter = ("entity_type", "action", "created_at")
    search_fields = ("entity_label", "entity_id", "actor__email")
    readonly_fields = (
        "id",
        "actor",
        "action",
        "entity_type",
        "entity_id",
        "entity_label",
        "changes",
        "requested_ip",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TaxRule)
class TaxRuleAdmin(admin.ModelAdmin):
    list_display = (
        "tax_category",
        "country_code",
        "state",
        "rate",
        "valid_from",
        "valid_until",
        "is_active",
    )
    list_filter = ("is_active", "country_code", "tax_category")
    search_fields = ("tax_category__name", "state", "note")
