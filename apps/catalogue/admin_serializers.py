import copy

from django.core.exceptions import ValidationError as DjangoValidationError

from apps.common import api_serializers as serializers

from .models import (
    Attribute,
    AttributeValue,
    Brand,
    CatalogueAuditEvent,
    Category,
    CategoryAttribute,
    ReturnPolicy,
    TaxCategory,
    TaxRule,
    Unit,
)


class ValidatedCatalogueModelSerializer(serializers.ModelSerializer):
    def validate(self, attributes):
        candidate = (
            copy.copy(self.instance) if self.instance is not None else self.Meta.model()
        )
        for field_name, value in attributes.items():
            setattr(candidate, field_name, value)

        try:
            candidate.full_clean()
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error
        return attributes


class AdminCategorySerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = Category
        fields = (
            "id",
            "name",
            "slug",
            "parent",
            "description",
            "image_url",
            "banner_url",
            "icon_url",
            "sort_order",
            "seo_title",
            "seo_description",
            "is_active",
            "commission_rate",
            "tax_category",
            "return_policy",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminBrandSerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = Brand
        fields = (
            "id",
            "name",
            "slug",
            "description",
            "logo_url",
            "website_url",
            "sort_order",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminUnitSerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = Unit
        fields = (
            "id",
            "name",
            "code",
            "symbol",
            "unit_type",
            "allows_decimal",
            "decimal_precision",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminAttributeSerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = Attribute
        fields = (
            "id",
            "name",
            "code",
            "data_type",
            "description",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminAttributeValueSerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = AttributeValue
        fields = (
            "id",
            "attribute",
            "value",
            "label",
            "colour_code",
            "image_url",
            "sort_order",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminCategoryAttributeSerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = CategoryAttribute
        fields = (
            "id",
            "category",
            "attribute",
            "unit",
            "sort_order",
            "is_required",
            "is_searchable",
            "is_filterable",
            "is_comparable",
            "is_variant",
            "show_in_specifications",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminTaxCategorySerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = TaxCategory
        fields = (
            "id",
            "name",
            "code",
            "description",
            "rate",
            "hsn_code",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminTaxRuleSerializer(ValidatedCatalogueModelSerializer):
    tax_category_name = serializers.CharField(
        source="tax_category.name", read_only=True
    )

    class Meta:
        model = TaxRule
        fields = (
            "id",
            "tax_category",
            "tax_category_name",
            "country_code",
            "state",
            "rate",
            "valid_from",
            "valid_until",
            "note",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class AdminReturnPolicySerializer(ValidatedCatalogueModelSerializer):
    class Meta:
        model = ReturnPolicy
        fields = (
            "id",
            "name",
            "code",
            "description",
            "return_window_days",
            "refund_allowed",
            "replacement_allowed",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class CatalogueAuditEventSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source="actor.email", allow_null=True)

    class Meta:
        model = CatalogueAuditEvent
        fields = (
            "id",
            "actor",
            "actor_email",
            "action",
            "entity_type",
            "entity_id",
            "entity_label",
            "changes",
            "requested_ip",
            "created_at",
        )
