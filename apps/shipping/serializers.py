import copy
from decimal import Decimal
from urllib.parse import urlparse

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction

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


class CarrierCredentialsSerializer(serializers.Serializer):
    credentials = serializers.DictField(
        child=serializers.CharField(
            max_length=8192, allow_blank=True, trim_whitespace=False
        ),
        write_only=True,
        required=False,
    )
    credential_status = serializers.SerializerMethodField()
    credential_schema = serializers.SerializerMethodField()

    def get_credential_status(self, owner):
        from .credentials import status

        return status(owner)

    def get_credential_schema(self, owner):
        from .credentials import schema

        return schema(
            owner.adapter_code
            if hasattr(owner, "adapter_code")
            else owner.provider.adapter_code
        )

    def validate(self, attrs):
        from .credentials import NATIVE_FIELDS, apply_credentials, status

        supplied = attrs.pop("credentials", None)
        candidate = copy.copy(self.instance) if self.instance else self.Meta.model()
        for key, value in attrs.items():
            setattr(candidate, key, value)
        adapter = (
            candidate.adapter_code
            if hasattr(candidate, "adapter_code")
            else candidate.provider.adapter_code
        )
        if (
            self.instance
            and hasattr(candidate, "adapter_code")
            and adapter != self.instance.adapter_code
        ):
            candidate.encrypted_credentials = b""
            attrs["encrypted_credentials"] = b""
        if supplied is not None:
            candidate.encrypted_credentials = apply_credentials(
                candidate, adapter, supplied
            )
            attrs["encrypted_credentials"] = candidate.encrypted_credentials
            if hasattr(candidate, "seller_id") and not candidate.credential_env_var:
                attrs["credential_env_var"] = (
                    f"SHIPPING_STORE_{candidate.seller_id.hex.upper()}_{adapter.upper()}_CREDENTIALS"
                )
                candidate.credential_env_var = attrs["credential_env_var"]
        if (
            candidate.is_active
            and (
                supplied is not None
                or (
                    adapter in NATIVE_FIELDS
                    and (self.instance is None or attrs.get("is_active") is True)
                )
            )
            and not status(candidate, adapter)["ready"]
        ):
            raise serializers.ValidationError(
                {
                    "credentials": (
                        "Enter the required carrier credentials "
                        "before enabling this connection."
                    )
                }
            )
        if (
            hasattr(candidate, "adapter_code")
            and self.instance
            and any(
                key in attrs and getattr(self.instance, key) != attrs[key]
                for key in (
                    "encrypted_credentials",
                    "credential_env_var",
                    "adapter_code",
                    "configuration",
                )
            )
        ):
            attrs.update(
                health_status="unknown",
                last_health_checked_at=None,
                last_health_error_code="",
            )
        return super().validate(attrs)


class ShippingProviderSerializer(
    CarrierCredentialsSerializer, ValidatedShippingModelSerializer
):
    settings = serializers.DictField(write_only=True, required=False)
    carrier_settings = serializers.SerializerMethodField()
    # Declared explicitly so the auto-generated unique validator (from the
    # "one global default" constraint) does not reject a new default with an
    # unreadable error; _save_provider replaces the previous default instead.
    is_global_default = serializers.BooleanField(required=False)

    def validate_code(self, value):
        value = value.strip().lower()
        matches = ShippingProvider.objects.filter(code__iexact=value)
        if self.instance:
            matches = matches.exclude(pk=self.instance.pk)
        if matches.exists():
            raise serializers.ValidationError(
                "A shipping provider with this code already exists. "
                "Edit the existing provider or use a different code."
            )
        return value

    def _save_provider(self, operation, attributes):
        try:
            with transaction.atomic():
                if attributes.get("is_global_default"):
                    # MySQL ignores the conditional "one global default"
                    # constraint, so keep the invariant in the application.
                    others = ShippingProvider.objects.select_for_update().filter(
                        is_global_default=True
                    )
                    if self.instance:
                        others = others.exclude(pk=self.instance.pk)
                    others.update(is_global_default=False)
                return operation(attributes)
        except (IntegrityError, DjangoValidationError) as error:
            code = attributes.get("code", self.instance.code if self.instance else "")
            matches = ShippingProvider.objects.filter(code__iexact=code)
            if self.instance:
                matches = matches.exclude(pk=self.instance.pk)
            if matches.exists():
                raise serializers.ValidationError(
                    {
                        "code": "A shipping provider with this code already exists. "
                        "Edit the existing provider or use a different code."
                    }
                ) from error
            raise

    def create(self, validated_data):
        return self._save_provider(super().create, validated_data)

    def update(self, instance, validated_data):
        return self._save_provider(
            lambda attributes: super(ShippingProviderSerializer, self).update(
                instance, attributes
            ),
            validated_data,
        )

    def get_carrier_settings(self, provider):
        from .credentials import SETTINGS

        allowed = {key for key, _, _ in SETTINGS.get(provider.adapter_code, [])}
        return {
            key: value
            for key, value in provider.configuration.items()
            if key in allowed
        }

    def validate(self, attrs):
        from .credentials import SETTINGS

        supplied = attrs.pop("settings", None)
        adapter = attrs.get(
            "adapter_code", self.instance.adapter_code if self.instance else ""
        )
        if supplied is not None:
            fields = {key: kind for key, _, kind in SETTINGS.get(adapter, [])}
            if set(supplied) - fields.keys():
                raise serializers.ValidationError(
                    {"settings": "Unsupported setting for this carrier."}
                )
            normalized = {}
            for key, value in supplied.items():
                kind = fields[key]
                valid = (
                    (kind == "boolean" and type(value) is bool)
                    or (kind == "number" and type(value) is int and value > 0)
                    or (kind == "text" and isinstance(value, str) and len(value) <= 120)
                )
                if not valid:
                    raise serializers.ValidationError(
                        {"settings": f"Invalid value for {key}."}
                    )
                normalized[key] = value.strip() if isinstance(value, str) else value
            attrs["configuration"] = {
                **(self.instance.configuration if self.instance else {}),
                **attrs.get("configuration", {}),
                **normalized,
            }
        return super().validate(attrs)

    def validate_adapter_code(self, value):
        from .providers.registry import registry

        try:
            registry.get(value)
        except LookupError as error:
            raise serializers.ValidationError("Unknown carrier integration.") from error
        return value

    class Meta:
        model = ShippingProvider
        extra_kwargs = {
            key: {"write_only": True}
            for key in ("configuration", "credential_env_var", "webhook_secret_env_var")
        }
        fields = (
            "id",
            "credentials",
            "credential_status",
            "credential_schema",
            "settings",
            "carrier_settings",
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
    # Seller cost, carrier booking internals and routing diagnostics are for the
    # store and the marketplace only, never for the buying customer.
    SELLER_ONLY_FIELDS = (
        "provider_snapshot",
        "provider_rate",
        "selection_reason",
        "failure_code",
        "customs",
        "package_snapshot",
        "provider_shipment_id",
    )

    def to_representation(self, instance):
        result = super().to_representation(instance)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            if request is not None:
                for field in self.SELLER_ONLY_FIELDS:
                    result.pop(field, None)
            return result
        from apps.accounts.permissions import IsAdmin

        if instance.seller_order.seller_id == user.pk or IsAdmin().has_permission(
            request, None
        ):
            return result
        for field in self.SELLER_ONLY_FIELDS:
            result.pop(field, None)
        snapshot = instance.provider_snapshot or {}
        result["provider_snapshot"] = {
            key: snapshot[key] for key in ("code", "name") if key in snapshot
        }
        return result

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
