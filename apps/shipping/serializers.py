import copy
from decimal import Decimal
from urllib.parse import urlparse

from django.core.exceptions import ValidationError as DjangoValidationError

from apps.common import api_serializers as serializers
from apps.inventory.models import Warehouse

from .models import (
    Shipment,
    ShipmentTrackingEvent,
    ShippingProvider,
    ShippingProviderAttempt,
    ShippingProviderRule,
    ShippingQuote,
    ShippingServiceArea,
)

SECRET_CONFIGURATION_TERMS = (
    "password",
    "secret",
    "credential",
    "access_token",
    "api_key",
)


class ValidatedShippingModelSerializer(serializers.ModelSerializer):
    def validate(self, attributes):
        candidate = (
            copy.copy(self.instance) if self.instance is not None else self.Meta.model()
        )
        for field_name, value in attributes.items():
            setattr(candidate, field_name, value)
        try:
            candidate.full_clean(validate_constraints=False)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error
        return attributes


class ShippingProviderSerializer(ValidatedShippingModelSerializer):
    class Meta:
        model = ShippingProvider
        extra_kwargs = {
            key: {"write_only": True}
            for key in ("configuration", "credential_env_var", "webhook_secret_env_var")
        }
        fields = (
            "id",
            "name",
            "code",
            "adapter_code",
            "configuration",
            "credential_env_var",
            "webhook_secret_env_var",
            "priority",
            "is_global_default",
            "fallback_enabled",
            "supports_cod",
            "supports_reverse_pickup",
            "maximum_weight",
            "maximum_length",
            "maximum_width",
            "maximum_height",
            "health_status",
            "last_health_checked_at",
            "last_health_error_code",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "health_status",
            "last_health_checked_at",
            "last_health_error_code",
            "created_at",
            "updated_at",
        )

    def validate_configuration(self, value):
        for key in value:
            normalized = str(key).casefold()
            if any(term in normalized for term in SECRET_CONFIGURATION_TERMS):
                raise serializers.ValidationError(
                    "Store secrets in the environment and reference them through "
                    "credential_env_var."
                )
        for key in (
            "rate_endpoint",
            "health_endpoint",
            "shipment_create_endpoint",
            "shipment_cancel_endpoint",
            "tracking_endpoint",
        ):
            endpoint = value.get(key)
            if endpoint and urlparse(str(endpoint)).scheme != "https":
                raise serializers.ValidationError(f"{key} must use HTTPS.")
        return value


class ShippingProviderRuleSerializer(ValidatedShippingModelSerializer):
    class Meta:
        model = ShippingProviderRule
        fields = "__all__"
        read_only_fields = ("id", "created_at", "updated_at")


class ShippingServiceAreaSerializer(ValidatedShippingModelSerializer):
    class Meta:
        model = ShippingServiceArea
        fields = "__all__"
        read_only_fields = ("id", "created_at", "updated_at")


class DestinationSerializer(serializers.Serializer):
    address_line_1 = serializers.CharField(max_length=255, required=False)
    city = serializers.CharField(max_length=120)
    state = serializers.CharField(max_length=120)
    postal_code = serializers.CharField(max_length=20)
    country_code = serializers.CharField(min_length=2, max_length=2)


class ShippingQuoteRequestSerializer(serializers.Serializer):
    warehouse = serializers.PrimaryKeyRelatedField(
        queryset=Warehouse.objects.filter(is_active=True).select_related("seller")
    )
    destination = DestinationSerializer()
    weight = serializers.DecimalField(
        max_digits=12,
        decimal_places=3,
        min_value=Decimal("0.001"),
    )
    length = serializers.DecimalField(
        max_digits=12,
        decimal_places=3,
        min_value=Decimal("0.001"),
        required=False,
    )
    width = serializers.DecimalField(
        max_digits=12,
        decimal_places=3,
        min_value=Decimal("0.001"),
        required=False,
    )
    height = serializers.DecimalField(
        max_digits=12,
        decimal_places=3,
        min_value=Decimal("0.001"),
        required=False,
    )
    declared_value = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0"),
        default=Decimal("0"),
    )
    cod = serializers.BooleanField(default=False)
    reverse = serializers.BooleanField(default=False)


class ShippingQuoteSerializer(serializers.ModelSerializer):
    provider_code = serializers.CharField(source="provider.code", read_only=True)
    provider_name = serializers.CharField(source="provider.name", read_only=True)

    class Meta:
        model = ShippingQuote
        fields = (
            "id",
            "provider_code",
            "provider_name",
            "warehouse",
            "destination",
            "rate",
            "currency",
            "estimated_days",
            "supports_cod",
            "selection_reason",
            "expires_at",
        )


class ShippingProviderAttemptSerializer(serializers.ModelSerializer):
    provider_code = serializers.CharField(source="provider.code", read_only=True)

    class Meta:
        model = ShippingProviderAttempt
        fields = (
            "id",
            "request_id",
            "provider",
            "provider_code",
            "warehouse",
            "seller",
            "shipment",
            "kind",
            "outcome",
            "destination",
            "requested_capabilities",
            "rate",
            "currency",
            "estimated_days",
            "safe_error_code",
            "selection_reason",
            "duration_ms",
            "created_at",
        )


class ShipmentTrackingEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = ShipmentTrackingEvent
        fields = (
            "id",
            "provider_event_id",
            "status",
            "occurred_at",
            "location",
            "description",
            "created_at",
        )


class ShipmentSerializer(serializers.ModelSerializer):
    estimate_changes = serializers.SerializerMethodField()

    def get_estimate_changes(self, obj):
        return list(
            obj.estimate_changes.values(
                "id",
                "previous_estimate",
                "estimated_delivery_at",
                "reason",
                "created_at",
            )
        )

    label_url = serializers.SerializerMethodField()
    shipment_items = serializers.SerializerMethodField()

    def get_label_url(self, obj):
        label = obj.labels.order_by("-created_at").first()
        return (
            f"/api/backend/shipping/labels/{label.id}/download.pdf/"
            if label
            else obj.label_url
        )

    def get_shipment_items(self, obj):
        return list(obj.shipment_items.values("order_item_id", "quantity", "snapshot"))

    provider_code = serializers.CharField(
        source="provider.code",
        read_only=True,
        allow_null=True,
    )
    order = serializers.UUIDField(
        source="seller_order.order_id",
        read_only=True,
    )
    tracking_events = ShipmentTrackingEventSerializer(many=True, read_only=True)

    class Meta:
        model = Shipment
        fields = (
            "id",
            "order",
            "seller_order",
            "provider_code",
            "status",
            "provider_shipment_id",
            "tracking_number",
            "provider_snapshot",
            "package_snapshot",
            "customs",
            "shipment_items",
            "provider_rate",
            "selection_reason",
            "failure_code",
            "label_url",
            "label_format",
            "estimated_delivery_at",
            "estimate_changes",
            "last_tracking_sync_at",
            "last_tracking_event_at",
            "tracking_events",
            "created_at",
            "updated_at",
            "cancelled_at",
            "delivered_at",
            "delivery_verification_required",
            "delivery_verified_at",
        )


class ShipmentCreateSerializer(serializers.Serializer):
    seller_order = serializers.UUIDField()
    idempotency_key = serializers.CharField(max_length=128)


class ShipmentReselectSerializer(serializers.Serializer):
    provider = serializers.PrimaryKeyRelatedField(
        queryset=ShippingProvider.objects.filter(is_active=True)
    )
    reason = serializers.CharField(max_length=255, min_length=3)
