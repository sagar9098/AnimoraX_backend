from apps.common import api_serializers as serializers

from .models import (
    LicenseActivation,
    LicenseAuditEvent,
    LicenseProduct,
    LicenseRelease,
)

PURCHASE_CODE_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class ActivateLicenseSerializer(serializers.Serializer):
    product_code = serializers.SlugField(max_length=64)
    # Reject malformed codes locally instead of spending Envato API quota.
    purchase_code = serializers.RegexField(
        PURCHASE_CODE_PATTERN,
        max_length=36,
        trim_whitespace=True,
        write_only=True,
        error_messages={
            "invalid": "Enter the purchase code from your CodeCanyon downloads page."
        },
    )
    customer_email = serializers.EmailField()
    domain = serializers.CharField(max_length=253)
    installation_id = serializers.UUIDField()
    app_version = serializers.CharField(max_length=32)
    environment = serializers.ChoiceField(choices=LicenseActivation.Environment.choices)


class TokenBoundSerializer(serializers.Serializer):
    token = serializers.CharField(write_only=True)
    domain = serializers.CharField(max_length=253)
    installation_id = serializers.UUIDField()


class ValidateLicenseSerializer(TokenBoundSerializer):
    app_version = serializers.CharField(max_length=32)


class TransferLicenseSerializer(TokenBoundSerializer):
    new_domain = serializers.CharField(max_length=253)
    new_installation_id = serializers.UUIDField()
    app_version = serializers.CharField(max_length=32)


class ReleaseCheckSerializer(TokenBoundSerializer):
    current_version = serializers.CharField(max_length=32)


class LicenseProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = LicenseProduct
        fields = (
            "id",
            "code",
            "name",
            "envato_item_id",
            "current_version",
            "maximum_production_activations",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class LicenseReleaseSerializer(serializers.ModelSerializer):
    class Meta:
        model = LicenseRelease
        fields = (
            "id",
            "product",
            "version",
            "download_url",
            "sha256",
            "release_notes",
            "requires_active_support",
            "published_at",
            "is_active",
        )
        read_only_fields = ("id",)

    def validate_download_url(self, value):
        if not value.startswith("https://"):
            raise serializers.ValidationError("Release downloads must use HTTPS.")
        return value

    def validate_sha256(self, value):
        clean = value.casefold()
        if len(clean) != 64 or any(char not in "0123456789abcdef" for char in clean):
            raise serializers.ValidationError(
                "Provide a lowercase 64-character SHA-256 digest."
            )
        return clean


class LicenseActivationAdminSerializer(serializers.ModelSerializer):
    product_code = serializers.CharField(source="purchase.product.code", read_only=True)
    buyer_username = serializers.CharField(
        source="purchase.buyer_username", read_only=True
    )

    class Meta:
        model = LicenseActivation
        fields = (
            "id",
            "product_code",
            "buyer_username",
            "installation_id",
            "domain",
            "environment",
            "status",
            "app_version",
            "activated_at",
            "last_validated_at",
            "grace_expires_at",
            "deactivated_at",
        )


class LicenseAuditSerializer(serializers.ModelSerializer):
    class Meta:
        model = LicenseAuditEvent
        fields = (
            "id",
            "activation",
            "action",
            "domain",
            "installation_id",
            "safe_code",
            "requested_ip",
            "metadata",
            "created_at",
        )
