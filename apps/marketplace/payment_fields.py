import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from rest_framework.exceptions import ValidationError
from rest_framework.viewsets import ModelViewSet

from apps.accounts.models import User
from apps.accounts.permissions import IsSeller
from apps.common import api_serializers as serializers

from .api import EnvelopeMixin
from .models import PayoutProfile


def validate_field_schema(value):
    if not isinstance(value, list) or len(value) > 20:
        raise ValidationError("Provide up to 20 payment field definitions.")
    seen = set()
    for field in value:
        if not isinstance(field, dict) or set(field) - {
            "key",
            "label",
            "type",
            "required",
        }:
            raise ValidationError(
                "Each field accepts key, label, type and required only."
            )
        key = field.get("key", "")
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key)
            or key in seen
        ):
            raise ValidationError("Field keys must be unique lowercase identifiers.")
        if any(
            word in key
            for word in ("password", "secret", "private_key", "card_number", "cvv")
        ):
            raise ValidationError(
                "Do not collect passwords, credentials or card details."
            )
        if (
            not isinstance(field.get("label"), str)
            or not 1 <= len(field["label"].strip()) <= 100
        ):
            raise ValidationError("Each field needs a label of up to 100 characters.")
        if field.get("type") not in {"text", "email", "number"} or not isinstance(
            field.get("required", False), bool
        ):
            raise ValidationError(
                "Choose text, email or number with a boolean required flag."
            )
        seen.add(key)
    return value


def validate_payment_details(schema, data):
    validate_field_schema(schema)
    if not isinstance(data, dict) or set(data) - {field["key"] for field in schema}:
        raise ValidationError("Payment details contain unknown fields.")
    output = {}
    for field in schema:
        value = data.get(field["key"], "")
        if (
            not isinstance(value, (str, int, Decimal))
            or isinstance(value, bool)
            or len(str(value)) > 500
        ):
            raise ValidationError(
                {field["key"]: "Enter a value of up to 500 characters."}
            )
        value = str(value).strip()
        if not value:
            if field.get("required"):
                raise ValidationError({field["key"]: "This field is required."})
            continue
        if field["type"] == "email":
            try:
                validate_email(value)
            except DjangoValidationError as error:
                raise ValidationError(
                    {field["key"]: "Enter a valid email address."}
                ) from error
        if field["type"] == "number":
            try:
                if not Decimal(value).is_finite():
                    raise InvalidOperation
            except InvalidOperation as error:
                raise ValidationError(
                    {field["key"]: "Enter a finite number."}
                ) from error
        output[field["key"]] = value
    return output


class PayoutProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayoutProfile
        exclude = ("seller",)
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        method = attrs.get("method", getattr(self.instance, "method", None))
        if not method or not method.is_active:
            raise ValidationError("Choose an active payout method.")
        attrs["payment_details"] = validate_payment_details(
            method.field_schema,
            attrs.get("payment_details", getattr(self.instance, "payment_details", {})),
        )
        name = attrs.get("name", getattr(self.instance, "name", ""))
        duplicate = PayoutProfile.objects.filter(
            seller=self.context["request"].user, name=name
        )
        if self.instance:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError(
                {"name": "A payout profile with this name already exists."}
            )
        return attrs


class PayoutProfileViewSet(EnvelopeMixin, ModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = PayoutProfileSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return PayoutProfile.objects.none()
        return PayoutProfile.objects.filter(seller=self.request.user).select_related(
            "method"
        )

    def save_profile(self, serializer):
        with transaction.atomic():
            User.objects.select_for_update().get(pk=self.request.user.pk)
            if serializer.validated_data.get("is_default", False):
                PayoutProfile.objects.filter(
                    seller=self.request.user, is_default=True
                ).update(is_default=False)
            serializer.save(seller=self.request.user)

    def perform_create(self, serializer):
        self.save_profile(serializer)

    def perform_update(self, serializer):
        self.save_profile(serializer)
