from django.db import transaction
from django.db.models import Max
from drf_spectacular.utils import extend_schema_field

from apps.common import api_serializers as serializers

from .models import (
    Theme,
    ThemeAssignment,
    ThemePreviewSession,
    ThemePublication,
    ThemeTokenOverride,
    ThemeVersion,
)
from .services import validate_theme_configuration


class ThemeVersionSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = ThemeVersion
        fields = ("id", "number", "state", "created_at", "updated_at")


class ThemeSerializer(serializers.ModelSerializer):
    latest_version = serializers.SerializerMethodField()
    allowed_scopes = serializers.SerializerMethodField()

    class Meta:
        model = Theme
        fields = (
            "id",
            "slug",
            "name",
            "description",
            "is_builtin",
            "is_enabled",
            "supports_dark_mode",
            "accessibility_status",
            "performance_level",
            "motion_profile",
            "latest_version",
            "allowed_scopes",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "is_builtin", "created_at", "updated_at")

    @extend_schema_field(ThemeVersionSummarySerializer(allow_null=True))
    def get_latest_version(self, obj):
        version = obj.versions.order_by("-number").first()
        return ThemeVersionSummarySerializer(version).data if version else None

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_allowed_scopes(self, obj):
        version = obj.versions.order_by("-number").first()
        return version.composition_rules.get("allowedScopes", []) if version else []


class ThemeVersionSerializer(serializers.ModelSerializer):
    theme_slug = serializers.CharField(source="theme.slug", read_only=True)

    class Meta:
        model = ThemeVersion
        fields = (
            "id",
            "theme",
            "theme_slug",
            "number",
            "state",
            "tokens",
            "component_styles",
            "composition_rules",
            "fallback_tokens",
            "source_version",
            "created_by",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "number",
            "state",
            "created_by",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        tokens = attrs.get("tokens", getattr(self.instance, "tokens", {}))
        components = attrs.get(
            "component_styles",
            getattr(self.instance, "component_styles", {}),
        )
        validate_theme_configuration(tokens, components)
        if self.instance and self.instance.state != ThemeVersion.State.DRAFT:
            raise serializers.ValidationError(
                "Published or archived versions are immutable. Create a draft."
            )
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        theme = Theme.objects.select_for_update().get(pk=validated_data["theme"].pk)
        latest = theme.versions.aggregate(value=Max("number"))["value"] or 0
        return ThemeVersion.objects.create(
            **validated_data,
            theme=theme,
            number=latest + 1,
            created_by=self.context["request"].user,
        )


class ThemeTokenOverrideSerializer(serializers.ModelSerializer):
    class Meta:
        model = ThemeTokenOverride
        fields = (
            "id",
            "version",
            "category",
            "token",
            "value",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate(self, attrs):
        version = attrs.get("version", getattr(self.instance, "version", None))
        if version and version.state != ThemeVersion.State.DRAFT:
            raise serializers.ValidationError(
                "Only draft theme versions can be customised."
            )
        token = attrs.get("token", getattr(self.instance, "token", ""))
        if not token or any(not part for part in token.split(".")):
            raise serializers.ValidationError(
                {"token": "Use a non-empty dotted semantic token path."}
            )
        return attrs


class ThemeAssignmentSerializer(serializers.ModelSerializer):
    theme_slug = serializers.CharField(source="version.theme.slug", read_only=True)
    version_number = serializers.IntegerField(source="version.number", read_only=True)

    class Meta:
        model = ThemeAssignment
        fields = (
            "id",
            "scope",
            "target_id",
            "version",
            "theme_slug",
            "version_number",
            "state",
            "starts_at",
            "ends_at",
            "priority",
            "created_by",
            "created_at",
            "updated_at",
        )


class ThemePublicationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ThemePublication
        fields = (
            "id",
            "assignment",
            "version",
            "previous_version",
            "action",
            "effective_at",
            "published_by",
            "created_at",
        )


class PublishThemeSerializer(serializers.Serializer):
    scope = serializers.ChoiceField(choices=ThemeAssignment.Scope.choices)
    target_id = serializers.CharField(
        max_length=120, allow_blank=True, required=False, default=""
    )
    effective_at = serializers.DateTimeField(required=False)

    def validate(self, attrs):
        targeted = {
            ThemeAssignment.Scope.SELLER_STOREFRONT,
            ThemeAssignment.Scope.CAMPAIGN,
            ThemeAssignment.Scope.LANDING_PAGE,
        }
        target = attrs.get("target_id", "")
        if attrs["scope"] in targeted and not target:
            raise serializers.ValidationError(
                {"target_id": "This scope requires a target."}
            )
        if attrs["scope"] not in targeted and target:
            raise serializers.ValidationError(
                {"target_id": "This scope must not have a target."}
            )
        return attrs


class PreviewCreateSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=("light", "dark"), default="light")
    overrides = serializers.JSONField(required=False, default=dict)


class ThemePreviewSerializer(serializers.ModelSerializer):
    class Meta:
        model = ThemePreviewSession
        fields = (
            "id",
            "version",
            "mode",
            "overrides",
            "expires_at",
            "created_at",
        )


class DuplicateThemeSerializer(serializers.Serializer):
    slug = serializers.SlugField(max_length=64)
    name = serializers.CharField(max_length=120)


class ThemeImportSerializer(serializers.Serializer):
    schema_version = serializers.IntegerField(min_value=1, max_value=1)
    slug = serializers.SlugField(max_length=64)
    name = serializers.CharField(max_length=120)
    description = serializers.CharField(required=False, allow_blank=True)
    supports_dark_mode = serializers.BooleanField(required=False)
    performance_level = serializers.ChoiceField(
        choices=Theme.Performance.choices, required=False
    )
    motion_profile = serializers.ChoiceField(
        choices=Theme.Motion.choices, required=False
    )
    version = serializers.JSONField()


class ThemeResolveQuerySerializer(serializers.Serializer):
    application = serializers.ChoiceField(
        choices=(
            ThemeAssignment.Scope.CUSTOMER_WEBSITE,
            ThemeAssignment.Scope.CUSTOMER_APP,
            ThemeAssignment.Scope.SELLER_APP,
            ThemeAssignment.Scope.ADMIN_PANEL,
            ThemeAssignment.Scope.SELLER_PANEL,
        ),
        default=ThemeAssignment.Scope.CUSTOMER_WEBSITE,
    )
    seller_id = serializers.CharField(required=False, allow_blank=True, default="")
    campaign_id = serializers.CharField(required=False, allow_blank=True, default="")
    page_id = serializers.CharField(required=False, allow_blank=True, default="")
    mode = serializers.ChoiceField(choices=("light", "dark"), default="light")
    low_end = serializers.BooleanField(default=False)
    reduced_motion = serializers.BooleanField(default=False)
