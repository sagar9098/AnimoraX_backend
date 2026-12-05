"""Seller application validation and server-owned store addresses."""

import re
import secrets
import unicodedata

from django.db import IntegrityError, transaction
from django.utils.text import slugify

from apps.catalogue.models import Category
from apps.common import api_serializers as serializers

from .models import SellerProfile

COUNTRIES = frozenset(
    (
        "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD "
        "BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA "
        "CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE "
        "DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA "
        "GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK "
        "HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP "
        "KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT "
        "LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS "
        "MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ "
        "OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS "
        "RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST "
        "SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW "
        "TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA "
        "ZM ZW"
    ).split()
)


def clean_name(value):
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    if (
        not 2 <= len(value) <= 180
        or not any(character.isalpha() for character in value)
        or any(
            character in "<>" or unicodedata.category(character) == "Cc"
            for character in value
        )
    ):
        raise serializers.ValidationError(
            "Enter a name between 2 and 180 characters, including at least one letter."
        )
    return value


def clean_mobile(value):
    value = re.sub(r"[\s()\-]", "", unicodedata.normalize("NFKC", value))
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
        raise serializers.ValidationError(
            "Include the country code, for example +919876543210."
        )
    return value


def clean_identifier(value):
    if value and (
        len(value) < 3
        or not any(character.isalnum() for character in value)
        or any(
            character in "<>" or unicodedata.category(character) == "Cc"
            for character in value
        )
    ):
        raise serializers.ValidationError("Enter a valid registration identifier.")
    return value


class SellerDetailsSerializer(serializers.Serializer):
    def to_representation(self, instance):
        return super().to_representation(instance) if instance else {}

    seller_type = serializers.ChoiceField(choices=("individual", "business"))
    product_type = serializers.ChoiceField(choices=("physical", "digital", "both"))
    category_ids = serializers.ListField(
        child=serializers.UUIDField(), min_length=1, max_length=10
    )
    category_names = serializers.ListField(
        child=serializers.CharField(), read_only=True
    )
    country_code = serializers.CharField(min_length=2, max_length=2)
    tax_registered = serializers.BooleanField(default=False)
    business_registration_number = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    contact_person = serializers.CharField(
        max_length=180, required=False, allow_blank=True, default=""
    )
    pickup_address = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    city = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    state = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    postal_code = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )

    def validate_category_ids(self, values):
        values = list(dict.fromkeys(values))
        if Category.objects.filter(pk__in=values, is_active=True).count() != len(
            values
        ):
            raise serializers.ValidationError(
                "Choose active product categories from the list."
            )
        return [str(value) for value in values]

    def validate_country_code(self, value):
        value = value.upper()
        if value not in COUNTRIES:
            raise serializers.ValidationError("Choose a country from the list.")
        return value

    def validate(self, values):
        errors = {}
        for key in ("seller_type", "product_type", "category_ids", "country_code"):
            if key not in values:
                errors[key] = "This field is required."
        if errors:
            raise serializers.ValidationError(errors)
        values.setdefault("tax_registered", False)
        for key in (
            "business_registration_number",
            "contact_person",
            "pickup_address",
            "city",
            "state",
            "postal_code",
        ):
            values.setdefault(key, "")
        if values["seller_type"] == "business":
            registration = values.get("business_registration_number", "")
            try:
                clean_identifier(registration)
                if not registration:
                    raise serializers.ValidationError("Required.")
            except serializers.ValidationError:
                errors["business_registration_number"] = (
                    "Enter your business registration number (at least three "
                    "characters)."
                )
            try:
                values["contact_person"] = clean_name(values.get("contact_person", ""))
            except serializers.ValidationError:
                errors["contact_person"] = (
                    "Enter the full name of your business contact."
                )
        else:
            values["business_registration_number"] = ""
            values["contact_person"] = ""
        if values["product_type"] in {"physical", "both"}:
            if len(values.get("pickup_address", "")) < 5 or not any(
                character.isalnum() for character in values["pickup_address"]
            ):
                errors["pickup_address"] = (
                    "Enter the address where your products will be dispatched from."
                )
            if len(values.get("city", "")) < 2 or not any(
                character.isalpha() for character in values["city"]
            ):
                errors["city"] = "Enter the dispatch city."
        else:
            for key in ("pickup_address", "city", "state", "postal_code"):
                values[key] = ""
        if errors:
            raise serializers.ValidationError(errors)
        return values


class SellerApplicationSerializer(serializers.Serializer):
    store_name = serializers.CharField(min_length=2, max_length=180)
    store_slug = serializers.CharField(read_only=True)
    legal_name = serializers.CharField(min_length=2, max_length=180)
    description = serializers.CharField(min_length=10, max_length=2000)
    support_email = serializers.EmailField(max_length=254)
    support_mobile = serializers.CharField(max_length=40)
    tax_identifier = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    onboarding_details = SellerDetailsSerializer()

    validate_store_name = staticmethod(clean_name)
    validate_legal_name = staticmethod(clean_name)
    validate_support_mobile = staticmethod(clean_mobile)

    def validate_support_email(self, value):
        value = value.casefold()
        if len(value) > 254:
            raise serializers.ValidationError(
                "Use an email address of at most 254 characters."
            )
        return value

    def validate(self, values):
        details = values["onboarding_details"]
        details["category_names"] = list(
            Category.objects.filter(
                pk__in=details["category_ids"], is_active=True
            ).values_list("name", flat=True)
        )
        if details["tax_registered"]:
            try:
                if not values.get("tax_identifier"):
                    raise serializers.ValidationError("Required.")
                values["tax_identifier"] = clean_identifier(values["tax_identifier"])
            except serializers.ValidationError:
                raise serializers.ValidationError(
                    {
                        ("tax_identifier"): (
                            "Enter a valid tax registration identifier (at least three "
                            "characters)."
                        )
                    }
                ) from None
        else:
            values["tax_identifier"] = ""
        if details["product_type"] in {"digital", "both"} and self.context.get(
            "enforce_product_setting", True
        ):
            from apps.marketplace.policies import business_settings

            if not business_settings().digital_products_enabled:
                raise serializers.ValidationError(
                    {
                        "onboarding_details": {
                            ("product_type"): (
                                "Digital product selling is currently unavailable."
                            )
                        }
                    }
                )
        return values


def create_profile_with_slug(*, user, **values):
    """Check existing addresses and retry a concurrent unique-key collision."""
    values.pop("store_slug", None)
    details = values.get("onboarding_details") or {}
    categories = details.get("category_ids") or []
    category = Category.objects.filter(pk=categories[0]).first() if categories else None
    brand = slugify(values.get("store_name", "")) or "store"
    category_slug = slugify(category.slug) if category else ""
    stem = (
        f"{brand}-{category_slug}"
        if category_slug and category_slug not in brand.split("-")
        else brand
    )
    stem = stem[:160].strip("-") or "store"
    country = slugify(details.get("country_code", "")) or "shop"
    for attempt in range(10):
        candidate = (
            stem
            if attempt == 0
            else f"{stem}-{country}"
            if attempt == 1
            else f"{stem}-{country}-{secrets.token_hex(3)}"
        )
        if SellerProfile.objects.filter(store_slug__iexact=candidate).exists():
            continue
        try:
            with transaction.atomic():
                return SellerProfile.objects.create(
                    user=user, store_slug=candidate, **values
                )
        except IntegrityError as error:
            if SellerProfile.objects.filter(user=user).exists():
                raise serializers.ValidationError(
                    {"profile": "Your seller profile already exists."}
                ) from error
            if "store_slug" not in str(error):
                raise
    raise serializers.ValidationError(
        {"store_name": "A store address could not be reserved. Please try again."}
    )
