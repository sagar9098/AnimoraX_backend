import re
from decimal import Decimal
from urllib.parse import urlparse

from rest_framework import serializers

from .models import (
    Payment,
    PaymentProvider,
    PaymentTransaction,
    Refund,
)

ENVIRONMENT_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,127}$")
SENSITIVE_CONFIGURATION_TERMS = (
    "secret",
    "password",
    "credential",
    "private_key",
    "access_token",
    "api_key",
)


def _contains_sensitive_key(value):
    if isinstance(value, dict):
        for key, nested in value.items():
            lowered = str(key).lower()
            if any(term in lowered for term in SENSITIVE_CONFIGURATION_TERMS):
                return True
            if _contains_sensitive_key(nested):
                return True
    if isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


class PaymentTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentTransaction
        fields = (
            "id",
            "transaction_type",
            "status",
            "provider_reference",
            "amount",
            "currency",
            "error_code",
            "snapshot",
            "created_at",
        )


class RefundSerializer(serializers.ModelSerializer):
    class Meta:
        model = Refund
        fields = (
            "id",
            "amount",
            "currency",
            "reason",
            "status",
            "provider_refund_id",
            "failure_code",
            "created_at",
            "processed_at",
        )


class PaymentSerializer(serializers.ModelSerializer):
    provider_code = serializers.CharField(source="provider.code", read_only=True)
    transactions = PaymentTransactionSerializer(many=True, read_only=True)
    refunds = RefundSerializer(many=True, read_only=True)

    class Meta:
        model = Payment
        fields = (
            "id",
            "order",
            "provider_code",
            "status",
            "amount",
            "refunded_amount",
            "currency",
            "provider_order_id",
            "provider_payment_id",
            "attempt_count",
            "failure_code",
            "paid_at",
            "transactions",
            "refunds",
            "created_at",
            "updated_at",
        )


class PaymentCreateSerializer(serializers.Serializer):
    order = serializers.UUIDField()
    idempotency_key = serializers.CharField(max_length=128)


class PaymentVerifySerializer(serializers.Serializer):
    provider_payment_id = serializers.CharField(max_length=128)
    signature = serializers.CharField(max_length=256, trim_whitespace=True)


class PaymentRetrySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128)


class PublicPaymentProviderSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    adapter_code = serializers.CharField()
    public_key = serializers.CharField(allow_blank=True)


class PublicPaymentConfigurationSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    provider = PublicPaymentProviderSerializer(allow_null=True)


class RefundCreateSerializer(serializers.Serializer):
    payment = serializers.UUIDField()
    amount = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    reason = serializers.CharField(max_length=255, required=False, default="")
    idempotency_key = serializers.CharField(max_length=128)


class PaymentProviderSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentProvider
        validators = ()
        extra_kwargs = {"is_default": {"validators": ()}}
        fields = (
            "id",
            "name",
            "code",
            "adapter_code",
            "key_id_env_var",
            "key_secret_env_var",
            "webhook_secret_env_var",
            "configuration",
            "is_active",
            "is_default",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate(self, attrs):
        adapter = attrs.get(
            "adapter_code",
            self.instance.adapter_code if self.instance else None,
        )
        required = ["webhook_secret_env_var", "key_secret_env_var"]
        if adapter == PaymentProvider.Adapter.RAZORPAY:
            required.append("key_id_env_var")
        for field_name in required:
            value = attrs.get(
                field_name,
                getattr(self.instance, field_name, "") if self.instance else "",
            )
            if not ENVIRONMENT_NAME.fullmatch(value):
                raise serializers.ValidationError(
                    {
                        field_name: (
                            "Use an uppercase environment-variable name; "
                            "never submit a credential value."
                        )
                    }
                )
        configuration = attrs.get(
            "configuration",
            self.instance.configuration if self.instance else {},
        )
        if _contains_sensitive_key(configuration):
            raise serializers.ValidationError(
                {
                    "configuration": (
                        "Credential-like keys are forbidden; use environment "
                        "variable references."
                    )
                }
            )
        base_url = configuration.get("base_url")
        if base_url and urlparse(base_url).scheme != "https":
            raise serializers.ValidationError(
                {"configuration": "Payment provider base_url must use HTTPS."}
            )
        return attrs
