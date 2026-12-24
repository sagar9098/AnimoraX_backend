import copy
import json
import re
from decimal import Decimal
from urllib.parse import urlparse

from apps.common import api_serializers as serializers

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
    gateway_parts = serializers.SerializerMethodField()

    def get_gateway_parts(self, refund):
        return [
            {
                "provider_code": part.provider.code,
                "provider_name": part.provider.name,
                "amount": str(part.amount),
                "status": part.status,
                "provider_refund_id": part.provider_refund_id,
                "charge": str(part.charge_id) if part.charge_id else None,
            }
            for part in refund.gateway_parts.select_related("provider").order_by(
                "created_at", "pk"
            )
        ]

    class Meta:
        model = Refund
        fields = (
            "id",
            "gateway_parts",
            "amount",
            "wallet_amount",
            "supplemental_amount",
            "destination",
            "currency",
            "reason",
            "status",
            "provider_refund_id",
            "failure_code",
            "created_at",
            "processed_at",
        )


class PaymentSerializer(serializers.ModelSerializer):
    provider_name = serializers.CharField(source="provider.name", read_only=True)
    provider_code = serializers.CharField(source="provider.code", read_only=True)
    transactions = PaymentTransactionSerializer(many=True, read_only=True)
    refunds = RefundSerializer(many=True, read_only=True)

    class Meta:
        model = Payment
        fields = (
            "id",
            "order",
            "provider_code",
            "provider_name",
            "status",
            "amount",
            "refunded_amount",
            "currency",
            "provider_order_id",
            "provider_payment_id",
            "checkout_url",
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
    provider = serializers.SlugField(max_length=64, required=False)


class PaymentVerifySerializer(serializers.Serializer):
    provider_payment_id = serializers.CharField(max_length=128)
    signature = serializers.CharField(
        max_length=512,
        trim_whitespace=True,
        required=False,
        allow_blank=True,
        default="",
    )


class PaymentRetrySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128)


class PublicPaymentProviderSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    adapter_code = serializers.CharField()
    public_key = serializers.CharField(allow_blank=True)
    supported_countries = serializers.ListField(child=serializers.CharField())
    supported_currencies = serializers.ListField(child=serializers.CharField())
    is_default = serializers.BooleanField()
    enabled = serializers.BooleanField()


class PublicPaymentConfigurationSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    provider = PublicPaymentProviderSerializer(allow_null=True)
    providers = PublicPaymentProviderSerializer(many=True)


class RefundCreateSerializer(serializers.Serializer):
    manual_reference = serializers.CharField(
        max_length=128, required=False, default="", allow_blank=True
    )
    payment = serializers.UUIDField()
    amount = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    reason = serializers.CharField(max_length=255, required=False, default="")
    idempotency_key = serializers.CharField(max_length=128)


class PaymentProviderSerializer(serializers.ModelSerializer):
    credentials = serializers.DictField(
        child=serializers.CharField(
            max_length=8192, allow_blank=True, trim_whitespace=False
        ),
        write_only=True,
        required=False,
    )
    credential_status = serializers.SerializerMethodField()

    def get_credential_status(self, provider):
        from .credentials import credential_status

        return credential_status(provider)

    def create(self, validated_data):
        validated_data.pop("credentials", None)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("credentials", None)
        return super().update(instance, validated_data)

    class Meta:
        model = PaymentProvider
        validators = ()
        extra_kwargs = {
            "is_default": {"validators": ()},
            "key_id_env_var": {"required": False},
            "key_secret_env_var": {"required": False},
            "webhook_secret_env_var": {"required": False},
        }
        fields = (
            "id",
            "credentials",
            "credential_status",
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
        if attrs.get("adapter_code") in {"wallet", "internal_cash"}:
            raise serializers.ValidationError(
                {
                    "adapter_code": (
                        "Internal payment methods cannot be configured "
                        "as external gateways."
                    )
                }
            )
        adapter = attrs.get(
            "adapter_code",
            self.instance.adapter_code if self.instance else None,
        )
        supplied = attrs.get("credentials")
        if supplied is not None:
            from .credentials import FIELDS

            if set(supplied) - set(FIELDS):
                raise serializers.ValidationError(
                    {"credentials": "Unknown credential field."}
                )
            # Keep legacy environment references as an optional fallback.
            for field in FIELDS.values():
                attrs.setdefault(
                    field,
                    getattr(self.instance, field, "")
                    or f"{adapter.upper()}_{field.removesuffix('_env_var').upper()}",
                )
        required = ["webhook_secret_env_var", "key_secret_env_var"]
        if adapter in {
            PaymentProvider.Adapter.RAZORPAY,
            PaymentProvider.Adapter.PAYPAL,
            PaymentProvider.Adapter.PHONEPE,
            PaymentProvider.Adapter.SSLCOMMERZ,
            PaymentProvider.Adapter.PAYTABS,
            PaymentProvider.Adapter.PAYMOB,
            PaymentProvider.Adapter.PAYTM,
            PaymentProvider.Adapter.LIQPAY,
            PaymentProvider.Adapter.SENANGPAY,
        }:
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
        for url_name in (
            "base_url",
            "auth_url",
            "return_url",
            "cancel_url",
            "callback_url",
        ):
            value = configuration.get(url_name)
            parsed = urlparse(value) if value else None
            if value and not (
                parsed.scheme == "https"
                or (
                    url_name != "base_url"
                    and parsed.scheme == "http"
                    and parsed.hostname in {"localhost", "127.0.0.1"}
                )
            ):
                raise serializers.ValidationError(
                    {
                        "configuration": (
                            f"Payment provider {url_name} must use HTTPS "
                            "(localhost HTTP is allowed for return URLs)."
                        )
                    }
                )
        active = attrs.get(
            "is_active", self.instance.is_active if self.instance else True
        )
        if (
            supplied is not None
            or active
            or (self.instance and self.instance.encrypted_credentials)
        ):
            from .credentials import (
                credential_status,
                encrypt_credentials,
                stored_credentials,
            )
            from .providers.base import PaymentProviderError

            candidate = copy.copy(self.instance) if self.instance else PaymentProvider()
            for name, value in attrs.items():
                if name != "credentials":
                    setattr(candidate, name, value)
            try:
                previous = stored_credentials(candidate)
            except PaymentProviderError as error:
                raise serializers.ValidationError(
                    {
                        "credentials": (
                            "Saved credentials cannot be decrypted. "
                            "Restore the original application SECRET_KEY "
                            "before updating this provider."
                        )
                    }
                ) from error
            if self.instance and adapter != self.instance.adapter_code:
                previous = {}
            merged = {
                **previous,
                **{
                    name: value
                    for name, value in (supplied or {}).items()
                    if value.strip()
                },
            }
            if adapter == "bkash" and merged.get("key_secret"):
                try:
                    bundle = json.loads(merged["key_secret"])
                    if not isinstance(bundle, dict):
                        raise ValueError
                    try:
                        old_bundle = json.loads(previous.get("key_secret", "{}"))
                    except (ValueError, TypeError):
                        old_bundle = {}
                    if isinstance(old_bundle, dict):
                        bundle = {
                            **old_bundle,
                            **{
                                key: value
                                for key, value in bundle.items()
                                if isinstance(value, str) and value.strip()
                            },
                        }
                    merged["key_secret"] = json.dumps(bundle)
                    if not isinstance(bundle, dict) or not all(
                        isinstance(bundle.get(key), str) and bundle[key].strip()
                        for key in ("app_key", "app_secret", "username", "password")
                    ):
                        raise ValueError
                except (ValueError, TypeError) as error:
                    raise serializers.ValidationError(
                        {
                            "credentials": (
                                "bKash requires app_key, app_secret, "
                                "username and password in its credentials JSON."
                            )
                        }
                    ) from error
            candidate.encrypted_credentials = (
                encrypt_credentials(merged) if merged else b""
            )
            if candidate.is_active and not credential_status(candidate)["ready"]:
                raise serializers.ValidationError(
                    {
                        "credentials": (
                            "Save all required gateway credentials "
                            "before activating this provider."
                        )
                    }
                )
            attrs["encrypted_credentials"] = candidate.encrypted_credentials
        return attrs
