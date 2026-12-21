"""Administrator-defined billing identifiers, separate from sales tax rates."""

import re

from apps.common import api_serializers as serializers


def default_tax_identifier_definitions():
    return [
        {
            "code": "gstin",
            "name": "GSTIN (India)",
            "validation": "gstin",
            "country": "IN",
        },
        {"code": "vat", "name": "VAT number", "validation": "vat", "country": ""},
    ]


class TaxIdentifierDefinitionSerializer(serializers.Serializer):
    code = serializers.RegexField(r"^[a-z][a-z0-9_]{0,11}$")
    name = serializers.CharField(max_length=80)
    validation = serializers.ChoiceField(
        choices=("gstin", "vat", "alphanumeric", "numeric")
    )
    country = serializers.RegexField(r"^([A-Z]{2})?$", allow_blank=True, default="")
    min_length = serializers.IntegerField(min_value=1, max_value=64, default=1)
    max_length = serializers.IntegerField(min_value=1, max_value=64, default=64)

    def validate(self, attrs):
        if attrs["min_length"] > attrs["max_length"]:
            raise serializers.ValidationError(
                "Minimum length cannot exceed maximum length."
            )
        builtins = {"gstin": "gstin", "vat": "vat"}
        if attrs["code"] in builtins and attrs["validation"] != builtins[attrs["code"]]:
            raise serializers.ValidationError(
                "Keep the standard validation for GSTIN and VAT."
            )
        return attrs


def identifier_number_error(definition, number, country):
    if definition.get("country") and definition["country"] != country:
        return "Choose the configured country for this tax identifier."
    validation = definition["validation"]
    if validation == "gstin":
        valid = country == "IN" and re.fullmatch(
            r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]", number
        )
    elif validation == "vat":
        valid = re.fullmatch(r"[A-Z]{2}[A-Z0-9]{6,14}", number) and number.startswith(
            country
        )
    else:
        valid = re.fullmatch(
            r"[0-9]+" if validation == "numeric" else r"[A-Z0-9]+", number
        )
    if not valid or not definition.get("min_length", 1) <= len(
        number
    ) <= definition.get("max_length", 64):
        return "Enter a valid number matching the configured tax identifier format."
    return None
