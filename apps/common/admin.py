from django.contrib import admin

from .models import MediaAsset


@admin.register(MediaAsset)
class MediaAssetAdmin(admin.ModelAdmin):
    list_display = (
        "original_name",
        "owner",
        "purpose",
        "status",
        "size",
        "created_at",
    )
    list_filter = ("purpose", "status")
    search_fields = ("original_name", "owner__email", "sha256")
    readonly_fields = (
        "storage_key",
        "sha256",
        "scan_reference",
        "safe_error_code",
        "uploaded_at",
        "scanned_at",
        "claimed_at",
        "claim_type",
        "claim_id",
        "created_at",
    )
