from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from .models import CustomerAccountArchive


@admin.register(CustomerAccountArchive)
class CustomerAccountArchiveAdmin(admin.ModelAdmin):
    list_display = ("user", "actor", "created_at")
    readonly_fields = ("user", "actor", "reason", "profile", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser


from .models import (
    OTPProvider,
    OTPProviderAttempt,
    OTPProviderRule,
    OTPRequest,
    SellerProfile,
    User,
)


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    ordering = ("email",)
    list_display = ("email", "mobile_number", "is_staff", "is_active")
    search_fields = ("email", "mobile_number", "first_name", "last_name")

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (
            "Personal information",
            {"fields": ("first_name", "last_name", "mobile_number")},
        ),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ),
            },
        ),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "mobile_number",
                    "password1",
                    "password2",
                    "is_staff",
                    "is_active",
                ),
            },
        ),
    )


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
    list_display = ("store_name", "user", "kyc_status", "submitted_at", "reviewed_at")
    list_filter = ("kyc_status",)
    search_fields = ("store_name", "store_slug", "user__email", "legal_name")
    readonly_fields = ("submitted_at", "reviewed_at", "reviewed_by")


@admin.register(OTPProvider)
class OTPProviderAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "adapter_code",
        "verification_mode",
        "is_active",
        "is_default",
        "priority",
    )
    list_filter = (
        "is_active",
        "is_default",
        "adapter_code",
        "verification_mode",
    )
    search_fields = ("name", "code")
    ordering = ("-is_default", "priority", "name")


@admin.register(OTPProviderRule)
class OTPProviderRuleAdmin(admin.ModelAdmin):
    list_display = (
        "country_code",
        "provider",
        "is_active",
        "is_default",
        "priority",
    )
    list_filter = ("country_code", "is_active", "is_default")
    search_fields = ("country_code", "provider__name", "provider__code")
    ordering = ("country_code", "-is_default", "priority")


@admin.register(OTPRequest)
class OTPRequestAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "mobile_number",
        "purpose",
        "status",
        "provider",
        "verification_attempts",
        "consumed_at",
        "created_at",
    )
    list_filter = ("purpose", "status", "provider")
    search_fields = ("mobile_number", "id")
    exclude = ("code_hash",)

    def get_readonly_fields(self, request, obj=None):
        return tuple(
            field.name for field in self.model._meta.fields if field.name != "code_hash"
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OTPProviderAttempt)
class OTPProviderAttemptAdmin(admin.ModelAdmin):
    list_display = (
        "otp_request",
        "provider",
        "succeeded",
        "error_code",
        "duration_ms",
        "created_at",
    )
    list_filter = ("succeeded", "provider")
    search_fields = ("otp_request__mobile_number", "provider_reference")
    readonly_fields = (
        "id",
        "otp_request",
        "provider",
        "succeeded",
        "error_code",
        "provider_reference",
        "duration_ms",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
