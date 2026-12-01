from drf_spectacular.helpers import lazy_serializer
from drf_spectacular.utils import extend_schema_field

from apps.common import api_serializers as serializers

from .models import (
    Attribute,
    AttributeValue,
    Brand,
    Category,
    CategoryAttribute,
    ReturnPolicy,
    TaxCategory,
    Unit,
)


class AttributeValueSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttributeValue
        fields = (
            "id",
            "value",
            "label",
            "colour_code",
            "image_url",
            "sort_order",
        )


class AttributeSerializer(serializers.ModelSerializer):
    values = serializers.SerializerMethodField()

    class Meta:
        model = Attribute
        fields = (
            "id",
            "name",
            "code",
            "data_type",
            "description",
            "values",
        )

    @extend_schema_field(AttributeValueSerializer(many=True))
    def get_values(self, obj):
        active_values = [value for value in obj.values.all() if value.is_active]
        return AttributeValueSerializer(active_values, many=True).data


class BrandSerializer(serializers.ModelSerializer):
    class Meta:
        model = Brand
        fields = (
            "id",
            "name",
            "slug",
            "description",
            "logo_url",
            "website_url",
        )


class UnitSerializer(serializers.ModelSerializer):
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
        )


class TaxCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = TaxCategory
        fields = ("id", "name", "code", "description", "rate")


class ReturnPolicySerializer(serializers.ModelSerializer):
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
        )


class CategoryTreeNodeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    slug = serializers.CharField()
    description = serializers.CharField()
    image_url = serializers.URLField(allow_blank=True)
    banner_url = serializers.URLField(allow_blank=True)
    icon_url = serializers.URLField(allow_blank=True)
    sort_order = serializers.IntegerField()
    seo_title = serializers.CharField(allow_blank=True)
    seo_description = serializers.CharField(allow_blank=True)
    commission_rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    tax_category = serializers.CharField(allow_null=True)
    return_policy = serializers.CharField(allow_null=True)
    children = serializers.SerializerMethodField()

    @extend_schema_field(
        lazy_serializer("apps.catalogue.serializers.CategoryTreeNodeSerializer")(
            many=True
        )
    )
    def get_children(self, obj):
        return CategoryTreeNodeSerializer(obj["children"], many=True).data


class CategoryTreeDataSerializer(serializers.Serializer):
    categories = CategoryTreeNodeSerializer(many=True)


class CategoryTreeResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = CategoryTreeDataSerializer()


class CategorySummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ("id", "name", "slug", "description")


class CategoryAttributeSerializer(serializers.ModelSerializer):
    attribute = AttributeSerializer(read_only=True)
    unit = UnitSerializer(read_only=True)

    class Meta:
        model = CategoryAttribute
        fields = (
            "id",
            "attribute",
            "unit",
            "sort_order",
            "is_required",
            "is_searchable",
            "is_filterable",
            "is_comparable",
            "is_variant",
            "show_in_specifications",
        )


class CategorySchemaDataSerializer(serializers.Serializer):
    category = CategorySummarySerializer()
    attributes = CategoryAttributeSerializer(many=True)


class CategorySchemaResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = CategorySchemaDataSerializer()
