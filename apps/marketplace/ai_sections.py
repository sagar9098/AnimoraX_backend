"""Product section suggestions and explicit, validated draft application."""

import json
from math import prod

from django.conf import settings
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.catalogue.models import (
    AttributeValue,
    Brand,
    Category,
    CategoryAttribute,
    Unit,
)
from apps.common import api_serializers as serializers
from apps.products.models import Product, ProductVariant
from apps.products.serializers import (
    ProductVariantSerializer,
    SellerProductSerializer,
    VariantGenerationRequestSerializer,
)
from apps.products.services.variants import (
    DuplicateVariantCombination,
    InvalidVariantCombination,
    generate_variant_combinations,
    update_variant,
)
from apps.products.services.workflow import record_product_event

from .ai import AIPromptSerializer, AIThrottle, generate_json, integration_settings
from .ai_history import account_ai_usage
from .api import EnvelopeMixin

SECTIONS = (
    "title",
    "description",
    "general",
    "pricing",
    "variations",
    "seo",
    "title_suggestions",
)
TEXT_FIELDS = {
    "title": {"name": 255},
    "description": {"description": 10000, "short_description": 500},
    "seo": {"seo_title": 255, "seo_description": 500, "search_keywords": 1000},
    "general": {
        "name": 255,
        "short_description": 500,
        "description": 10000,
        "search_keywords": 1000,
    },
}
PRICE_FIELDS = ("mrp", "selling_price", "weight", "length", "width", "height")


class SectionPromptSerializer(AIPromptSerializer):
    section = serializers.ChoiceField(choices=SECTIONS)
    variant = serializers.UUIDField(required=False, allow_null=True)
    locale = serializers.RegexField(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$", default="en")


class ApplySectionSerializer(serializers.Serializer):
    section = serializers.ChoiceField(choices=SECTIONS[:-1])
    values = serializers.JSONField()
    base_updated_at = serializers.DateTimeField()
    variant = serializers.UUIDField(required=False, allow_null=True)
    variant_updated_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_values(self, value):
        if not isinstance(value, dict) or not value or len(value) > 20:
            raise ValidationError("Supply a reviewed section object.")
        return value


def product_context(product):
    attribute_ids = CategoryAttribute.objects.filter(
        category=product.category, is_variant=True, attribute__is_active=True
    ).values_list("attribute_id", flat=True)
    return {
        "categories": list(
            Category.objects.filter(is_active=True)
            .order_by("name")
            .values("id", "name")[:1000]
        ),
        "brands": list(
            Brand.objects.filter(is_active=True)
            .order_by("name")
            .values("id", "name")[:1000]
        ),
        "units": list(
            Unit.objects.filter(is_active=True)
            .order_by("name")
            .values("id", "name")[:200]
        ),
        "options": list(
            AttributeValue.objects.filter(
                attribute_id__in=attribute_ids, is_active=True
            ).values("id", "label", "value", "attribute_id", "attribute__name")[:1000]
        ),
        "variants": list(
            product.variants.filter(is_active=True)
            .order_by("-is_default", "pk")
            .values("id", "title", "sku", "mrp", "selling_price", "updated_at")
        ),
    }


def section_schema(section, context):
    if section == "title_suggestions":
        return {
            "titles": {
                "type": "array",
                "items": {"type": "string", "maxLength": 255},
                "minItems": 3,
                "maxItems": 8,
            }
        }
    if section == "pricing":
        return {field: {"type": ["string", "null"]} for field in PRICE_FIELDS}
    if section == "variations":
        allowed = [str(option["id"]) for option in context["options"]]
        if not allowed:
            raise ValidationError(
                "Configure variant attribute options for this category first."
            )
        return {
            "attribute_value_groups": {
                "type": "array",
                "minItems": 1,
                "maxItems": 10,
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 30,
                    "items": {"type": "string", "enum": allowed},
                },
            },
            "sku_prefix": {
                "type": "string",
                "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$",
            },
            "mrp": {"type": "string"},
            "selling_price": {"type": "string"},
            "requires_shipping": {"type": "boolean"},
            "shipping_lead_days": {"type": "integer", "minimum": 0, "maximum": 365},
        }
    properties = {
        key: {"type": "string", "maxLength": length}
        for key, length in TEXT_FIELDS[section].items()
    }
    if section == "general":
        if not context["categories"] or not context["units"]:
            raise ValidationError(
                "Configure active catalogue categories and units first."
            )
        for field, choices in (("category", "categories"), ("base_unit", "units")):
            properties[field] = {
                "type": "string",
                "enum": [str(row["id"]) for row in context[choices]],
            }
        properties["brand"] = {
            "type": ["string", "null"],
            "enum": [None, *[str(row["id"]) for row in context["brands"]]],
        }
    return properties


def validate_section(section, values, product, variant, request):
    if section == "pricing":
        if not variant:
            raise ValidationError("Choose a variant belonging to this product.")
        if set(values) - set(PRICE_FIELDS):
            raise ValidationError(
                "Only pricing and dimensions can be applied by this tool."
            )
        form = ProductVariantSerializer(variant, data=values, partial=True)
    elif section == "variations":
        form = VariantGenerationRequestSerializer(data=values)
    else:
        allowed = set(TEXT_FIELDS[section]) | (
            {"category", "brand", "base_unit"} if section == "general" else set()
        )
        if set(values) - allowed:
            raise ValidationError(
                "The draft contains fields outside the selected section."
            )
        form = SellerProductSerializer(
            product, data=values, partial=True, context={"request": request}
        )
    form.is_valid(raise_exception=True)
    data = dict(form.validated_data)
    if section == "variations":
        allowed_ids = set(
            CategoryAttribute.objects.filter(
                category=product.category, is_variant=True, attribute__is_active=True
            ).values_list("attribute_id", flat=True)
        )
        groups = data["attribute_value_groups"]
        group_attributes = []
        seen = set()
        for group in groups:
            attributes = {value.attribute_id for value in group}
            if (
                not group
                or len(attributes) != 1
                or not attributes.issubset(allowed_ids)
            ):
                raise ValidationError(
                    "Choose active values from one configured category "
                    "attribute per group."
                )
            if any(value.pk in seen for value in group):
                raise ValidationError("Attribute values cannot repeat.")
            seen.update(value.pk for value in group)
            group_attributes.append(next(iter(attributes)))
        if (
            len(group_attributes) != len(set(group_attributes))
            or prod(len(group) for group in groups)
            > settings.PRODUCT_MAX_GENERATED_VARIANTS
        ):
            raise ValidationError(
                "The attribute groups repeat or exceed the configured variant limit."
            )
    return form, data


def plain_values(values):
    result = {}
    for key, value in values.items():
        if key == "attribute_value_groups":
            result[key] = [[str(item.pk) for item in group] for group in value]
        elif hasattr(value, "pk"):
            result[key] = str(value.pk)
        elif value is None or isinstance(value, (str, bool, int)):
            result[key] = value
        else:
            result[key] = str(value)
    return result


class ProductSectionView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = SectionPromptSerializer
    throttle_classes = (AIThrottle,)
    operation = "generate"

    def get_serializer_class(self):
        return (
            ApplySectionSerializer
            if self.operation == "apply"
            else SectionPromptSerializer
        )

    def product(self, request, product_id, lock=False):
        qs = Product.objects.select_for_update() if lock else Product.objects.all()
        if not IsAdmin().has_permission(request, self):
            qs = qs.filter(seller=request.user)
        return get_object_or_404(qs, pk=product_id)

    def get(self, request, product_id):
        product = self.product(request, product_id)
        return Response(
            {
                **product_context(product),
                "enabled": integration_settings().ai_sections_enabled,
                "updated_at": product.updated_at,
            }
        )

    def post(self, request, product_id):
        if self.operation == "apply":
            return self.apply(request, product_id)
        config = integration_settings()
        if not config.ai_sections_enabled or (
            not config.ai_seller_enabled and not IsAdmin().has_permission(request, self)
        ):
            raise ValidationError(
                "Product section AI tools are disabled by the administrator."
            )
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        product = self.product(request, product_id)
        variant = (
            get_object_or_404(
                ProductVariant, pk=data["variant"], product=product, is_active=True
            )
            if data.get("variant")
            else None
        )
        if data["section"] == "pricing" and not variant:
            raise ValidationError(
                "Choose the variant whose pricing you want to update."
            )
        context = product_context(product)
        properties = section_schema(data["section"], context)
        with account_ai_usage(request, f"product_ai_{data['section']}"):
            result = generate_json(
                instruction=(
                    "Fill the requested ecommerce product section from supplied"
                    " facts only, in the requested language. Use only supplied "
                    "catalogue IDs. Never invent prices, specifications or "
                    "certifications. Keep unknown pricing/dimensions null; use "
                    "supplied current prices when describing existing variants."
                    " These are suggestions for explicit review, not "
                    "authorization to modify a product."
                ),
                prompt=json.dumps(
                    {
                        "section": data["section"],
                        "locale": data["locale"],
                        "facts": data["prompt"],
                        "product": {
                            "name": product.name,
                            "description": product.description[:4000],
                        },
                        "catalogue": context,
                        "selected_variant": {
                            field: getattr(variant, field) for field in PRICE_FIELDS
                        }
                        if variant
                        else None,
                    },
                    default=str,
                ),
                schema={
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
            )
            if data["section"] == "title_suggestions":
                result = {
                    "titles": serializers.ListField(
                        child=serializers.CharField(max_length=255),
                        min_length=3,
                        max_length=8,
                    ).run_validation(result.get("titles"))
                }
            else:
                result = {
                    key: value for key, value in result.items() if value is not None
                }
                if not result:
                    raise ValidationError(
                        "No factual values could be generated. Add the missing "
                        "product facts."
                    )
                _, values = validate_section(
                    data["section"], result, product, variant, request
                )
                result = plain_values(values)
        return Response(
            {
                "values": result,
                "product_updated_at": product.updated_at,
                "variant_updated_at": variant.updated_at if variant else None,
            }
        )

    @transaction.atomic
    def apply(self, request, product_id):
        config = integration_settings()
        if not config.ai_sections_enabled or (
            not config.ai_seller_enabled and not IsAdmin().has_permission(request, self)
        ):
            raise ValidationError(
                "Product section AI tools are disabled by the administrator."
            )
        form = ApplySectionSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        product = self.product(request, product_id, lock=True)
        if product.status not in {"draft", "rejected"}:
            raise ValidationError(
                "Apply AI suggestions only to a draft or rejected product."
            )
        if product.updated_at != data["base_updated_at"]:
            raise ValidationError(
                "The product changed. Reload and generate the section again."
            )
        variant = (
            get_object_or_404(
                ProductVariant.objects.select_for_update(),
                pk=data["variant"],
                product=product,
                is_active=True,
            )
            if data.get("variant")
            else None
        )
        if data["section"] == "pricing" and (
            not variant or variant.updated_at != data.get("variant_updated_at")
        ):
            raise ValidationError(
                "The variant changed. Reload its current pricing first."
            )
        serializer, values = validate_section(
            data["section"], data["values"], product, variant, request
        )
        try:
            if data["section"] == "variations":
                groups, prefix = (
                    values.pop("attribute_value_groups"),
                    values.pop("sku_prefix"),
                )
                generate_variant_combinations(
                    product=product,
                    attribute_value_groups=groups,
                    sku_prefix=prefix,
                    variant_defaults=values,
                )
            elif data["section"] == "pricing":
                update_variant(
                    variant=variant, attribute_values=None, variant_data=values
                )
            else:
                serializer.save()
        except (
            InvalidVariantCombination,
            DuplicateVariantCombination,
            IntegrityError,
        ) as error:
            raise ValidationError(
                "The suggested variant setup conflicts with this product. "
                "Review it before applying."
            ) from error
        product.save(update_fields=("updated_at",))
        record_product_event(
            product=product,
            actor=request.user,
            action="update",
            requested_ip=request.META.get("REMOTE_ADDR"),
            details={"ai_section": data["section"]},
        )
        return Response({"saved": True, "updated_at": product.updated_at})
