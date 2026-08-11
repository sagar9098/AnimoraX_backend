from django.contrib import admin

from .models import (
    Product,
    ProductAttributeValue,
    ProductAuditEvent,
    ProductImage,
    ProductVariant,
    ProductVariantAttribute,
    SearchQueryEvent,
    SearchSynonym,
)


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 0


class ProductSpecificationInline(admin.TabularInline):
    model = ProductAttributeValue
    extra = 0


class ProductVariantAttributeInline(admin.TabularInline):
    model = ProductVariantAttribute
    extra = 0


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "seller",
        "category",
        "status",
        "submitted_at",
        "reviewed_at",
    )
    list_filter = ("status", "category", "brand")
    search_fields = ("name", "slug", "seller__email", "search_keywords")
    autocomplete_fields = (
        "seller",
        "category",
        "brand",
        "base_unit",
        "reviewed_by",
    )
    readonly_fields = ("status", "submitted_at", "reviewed_at", "reviewed_by")
    inlines = (ProductImageInline, ProductSpecificationInline)


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
    list_display = (
        "sku",
        "product",
        "selling_price",
        "mrp",
        "is_default",
        "is_active",
    )
    list_filter = ("is_default", "is_active", "requires_shipping")
    search_fields = ("sku", "barcode", "title", "product__name")
    autocomplete_fields = ("product",)
    readonly_fields = ("combination_key",)
    inlines = (ProductVariantAttributeInline,)


@admin.register(ProductAuditEvent)
class ProductAuditEventAdmin(admin.ModelAdmin):
    list_display = (
        "product",
        "action",
        "actor",
        "from_status",
        "to_status",
        "created_at",
    )
    list_filter = ("action", "from_status", "to_status", "created_at")
    search_fields = ("product__name", "actor__email")
    readonly_fields = (
        "id",
        "product",
        "actor",
        "action",
        "from_status",
        "to_status",
        "details",
        "requested_ip",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SearchSynonym)
class SearchSynonymAdmin(admin.ModelAdmin):
    list_display = ("phrase", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("phrase",)


@admin.register(SearchQueryEvent)
class SearchQueryEventAdmin(admin.ModelAdmin):
    list_display = ("query", "results_count", "created_at")
    search_fields = ("query",)
    readonly_fields = ("id", "query", "results_count", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
