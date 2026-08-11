from django.contrib import admin

from .models import (
    LicenseActivation,
    LicenseAuditEvent,
    LicenseProduct,
    LicensePurchase,
    LicenseRelease,
)


@admin.register(LicenseProduct)
class LicenseProductAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "current_version", "is_active")


@admin.register(LicensePurchase)
class LicensePurchaseAdmin(admin.ModelAdmin):
    list_display = (
        "buyer_username",
        "product",
        "license_type",
        "is_revoked",
    )
    exclude = ("encrypted_purchase_code", "purchase_code_hash")


@admin.register(LicenseActivation)
class LicenseActivationAdmin(admin.ModelAdmin):
    list_display = (
        "domain",
        "environment",
        "status",
        "app_version",
        "last_validated_at",
    )


@admin.register(LicenseRelease)
class LicenseReleaseAdmin(admin.ModelAdmin):
    list_display = ("product", "version", "published_at", "is_active")


@admin.register(LicenseAuditEvent)
class LicenseAuditEventAdmin(admin.ModelAdmin):
    list_display = ("action", "domain", "safe_code", "created_at")
    readonly_fields = tuple(field.name for field in LicenseAuditEvent._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
