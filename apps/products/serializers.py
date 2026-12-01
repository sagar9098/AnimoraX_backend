import copy
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from drf_spectacular.utils import extend_schema_field

from apps.catalogue.models import AttributeValue, CategoryAttribute
from apps.common import api_serializers as serializers
from apps.common.media import claim_media_assets
from apps.common.models import MediaAsset

from .models import (
    Product,
    ProductAttributeValue,
    ProductAuditEvent,
    ProductImage,
    ProductVariant,
    ProductVariantAttribute,
    SearchSynonym,
)


class ValidatedProductModelSerializer(serializers.ModelSerializer):
    def candidate_overrides(self):
        return {}

    def validate(self, attributes):
        candidate = (
            copy.copy(self.instance) if self.instance is not None else self.Meta.model()
        )
        for field_name, value in attributes.items():
            setattr(candidate, field_name, value)
        for field_name, value in self.candidate_overrides().items():
            setattr(candidate, field_name, value)
        try:
            candidate.full_clean()
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error
        return attributes


class SellerProductSerializer(ValidatedProductModelSerializer):
    seller_email = serializers.EmailField(source="seller.email", read_only=True)

    class Meta:
        model = Product
        fields = (
            "id",
            "seller",
            "seller_email",
            "category",
            "brand",
            "base_unit",
            "name",
            "slug",
            "short_description",
            "description",
            "search_keywords",
            "minimum_quantity",
            "maximum_quantity",
            "quantity_step",
            "seo_title",
            "youtube_video_id",
            "seo_description",
            "status",
            "rejection_reason",
            "submitted_at",
            "reviewed_at",
            "reviewed_by",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "seller",
            "status",
            "rejection_reason",
            "submitted_at",
            "reviewed_at",
            "reviewed_by",
            "created_at",
            "updated_at",
        )

    def candidate_overrides(self):
        if self.instance is None:
            return {"seller": self.context["request"].user}
        return {}

    def validate(self, attributes):
        attributes = super().validate(attributes)
        unit = attributes.get(
            "base_unit",
            self.instance.base_unit if self.instance else None,
        )
        if unit is None:
            return attributes

        precision = unit.decimal_precision if unit.allows_decimal else 0
        for field_name in (
            "minimum_quantity",
            "maximum_quantity",
            "quantity_step",
        ):
            value = attributes.get(
                field_name,
                getattr(self.instance, field_name, None) if self.instance else None,
            )
            if value is None:
                continue
            decimal_places = max(
                0,
                -Decimal(value).normalize().as_tuple().exponent,
            )
            if decimal_places > precision:
                raise serializers.ValidationError(
                    {
                        field_name: (
                            f"This unit supports at most {precision} decimal places."
                        )
                    }
                )
        return attributes


class ProductImageSerializer(ValidatedProductModelSerializer):
    asset = serializers.UUIDField(write_only=True, required=False)
    asset_id = serializers.UUIDField(read_only=True)
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = ProductImage
        fields = (
            "id",
            "product",
            "variant",
            "asset",
            "asset_id",
            "image_url",
            "alt_text",
            "sort_order",
            "is_primary",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def get_image_url(self, image):
        if image.asset_id:
            return f"/api/backend/uploads/{image.asset_id}/download/"
        return image.image_url

    def validate(self, attributes):
        asset_id = attributes.pop("asset", None)
        attributes = super().validate(attributes)
        if asset_id is not None:
            attributes["asset"] = asset_id
        if self.instance is None and "asset" not in attributes:
            raise serializers.ValidationError(
                {"asset": "Upload and scan a product image first."}
            )
        return attributes

    def create(self, validated_data):
        asset_id = validated_data.pop("asset")
        image_id = uuid.uuid4()
        with transaction.atomic():
            try:
                asset = claim_media_assets(
                    owner=self.context["request"].user,
                    asset_ids=[asset_id],
                    purpose=MediaAsset.Purpose.PRODUCT_IMAGE,
                    claim_type="product_image",
                    claim_id=image_id,
                )[0]
            except DjangoValidationError as error:
                raise serializers.ValidationError({"asset": error.messages}) from error
            return ProductImage.objects.create(
                id=image_id,
                asset=asset,
                **validated_data,
            )

    def update(self, instance, validated_data):
        asset_id = validated_data.pop("asset", None)
        with transaction.atomic():
            image = super().update(instance, validated_data)
            if asset_id:
                try:
                    asset = claim_media_assets(
                        owner=self.context["request"].user,
                        asset_ids=[asset_id],
                        purpose=MediaAsset.Purpose.PRODUCT_IMAGE,
                        claim_type="product_image",
                        claim_id=image.id,
                    )[0]
                except DjangoValidationError as error:
                    raise serializers.ValidationError(
                        {"asset": error.messages}
                    ) from error
                image.asset = asset
                image.save(update_fields=("asset", "updated_at"))
            return image


class ProductSpecificationSerializer(ValidatedProductModelSerializer):
    attribute_name = serializers.CharField(
        source="attribute.name",
        read_only=True,
    )
    display_value = serializers.SerializerMethodField()

    class Meta:
        model = ProductAttributeValue
        fields = (
            "id",
            "product",
            "attribute",
            "attribute_name",
            "attribute_value",
            "value",
            "unit",
            "display_value",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    @extend_schema_field(serializers.CharField())
    def get_display_value(self, specification):
        value = (
            specification.attribute_value.label
            if specification.attribute_value_id
            else specification.value
        )
        if specification.unit_id:
            return f"{value} {specification.unit.symbol}".strip()
        return value

    def validate(self, attributes):
        attributes = super().validate(attributes)
        product = attributes.get(
            "product",
            self.instance.product if self.instance else None,
        )
        attribute = attributes.get(
            "attribute",
            self.instance.attribute if self.instance else None,
        )
        if product and attribute:
            assignment = CategoryAttribute.objects.filter(
                category=product.category,
                attribute=attribute,
                is_variant=False,
            ).first()
            if assignment is None:
                raise serializers.ValidationError(
                    {
                        "attribute": (
                            "This attribute is not a product specification "
                            "for the selected category."
                        )
                    }
                )
            supplied_unit = attributes.get(
                "unit",
                self.instance.unit if self.instance else None,
            )
            if assignment.unit_id and (
                supplied_unit is None or supplied_unit.id != assignment.unit_id
            ):
                raise serializers.ValidationError(
                    {"unit": "Use the unit configured by the category schema."}
                )
        return attributes


class VariantAttributeSerializer(serializers.ModelSerializer):
    attribute_name = serializers.CharField(
        source="attribute.name",
        read_only=True,
    )
    value = serializers.CharField(
        source="attribute_value.value",
        read_only=True,
    )
    label = serializers.CharField(
        source="attribute_value.label",
        read_only=True,
    )

    class Meta:
        model = ProductVariantAttribute
        fields = (
            "id",
            "attribute",
            "attribute_name",
            "attribute_value",
            "value",
            "label",
        )


class ProductVariantSerializer(serializers.ModelSerializer):
    attribute_values = serializers.PrimaryKeyRelatedField(
        queryset=AttributeValue.objects.filter(is_active=True),
        many=True,
        write_only=True,
        required=False,
    )
    attributes = VariantAttributeSerializer(
        source="attribute_assignments",
        many=True,
        read_only=True,
    )

    class Meta:
        model = ProductVariant
        fields = (
            "id",
            "product",
            "title",
            "sku",
            "barcode",
            "mrp",
            "selling_price",
            "weight",
            "length",
            "width",
            "height",
            "requires_shipping",
            "shipping_lead_days",
            "hs_code",
            "country_of_origin",
            "is_default",
            "is_active",
            "attribute_values",
            "attributes",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate(self, attributes):
        candidate = (
            copy.copy(self.instance) if self.instance is not None else ProductVariant()
        )
        for field_name, value in attributes.items():
            if field_name != "attribute_values":
                setattr(candidate, field_name, value)
        try:
            candidate.full_clean(exclude=("combination_key",))
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error
        return attributes


class PublicProductVariantSerializer(ProductVariantSerializer):
    available_quantity = serializers.SerializerMethodField()
    is_in_stock = serializers.SerializerMethodField()

    class Meta(ProductVariantSerializer.Meta):
        fields = ProductVariantSerializer.Meta.fields + (
            "available_quantity",
            "is_in_stock",
        )
        read_only_fields = ProductVariantSerializer.Meta.read_only_fields + (
            "available_quantity",
            "is_in_stock",
        )

    def _balances(self, variant):
        balances = getattr(variant, "public_inventory_balances", None)
        if balances is not None:
            return balances
        return variant.inventory_balances.filter(warehouse__is_active=True)

    @extend_schema_field(serializers.DecimalField(max_digits=15, decimal_places=3))
    def get_available_quantity(self, variant):
        return sum(
            (
                balance.on_hand_quantity - balance.reserved_quantity
                for balance in self._balances(variant)
            ),
            Decimal("0.000"),
        )

    @extend_schema_field(serializers.BooleanField())
    def get_is_in_stock(self, variant):
        return any(
            balance.allow_backorder
            or balance.on_hand_quantity > balance.reserved_quantity
            for balance in self._balances(variant)
        )


class VariantGenerationRequestSerializer(serializers.Serializer):
    attribute_value_groups = serializers.ListField(
        child=serializers.ListField(child=serializers.UUIDField()),
        allow_empty=False,
    )
    sku_prefix = serializers.RegexField(
        regex=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$",
        max_length=80,
    )
    mrp = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0)
    selling_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=0,
    )
    requires_shipping = serializers.BooleanField(default=True)
    shipping_lead_days = serializers.IntegerField(default=0, min_value=0)

    def validate(self, attributes):
        if attributes["selling_price"] > attributes["mrp"]:
            raise serializers.ValidationError(
                {"selling_price": "Selling price cannot exceed MRP."}
            )

        value_ids = [
            value_id
            for group in attributes["attribute_value_groups"]
            for value_id in group
        ]
        values = {
            value.id: value
            for value in AttributeValue.objects.filter(
                id__in=value_ids,
                is_active=True,
            ).select_related("attribute")
        }
        if len(values) != len(set(value_ids)):
            raise serializers.ValidationError(
                {
                    "attribute_value_groups": (
                        "Every option value must exist, be active, and appear once."
                    )
                }
            )
        attributes["attribute_value_groups"] = [
            [values[value_id] for value_id in group]
            for group in attributes["attribute_value_groups"]
        ]
        return attributes


class ProductAuditEventSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source="actor.email", allow_null=True)

    class Meta:
        model = ProductAuditEvent
        fields = (
            "id",
            "product",
            "actor",
            "actor_email",
            "action",
            "from_status",
            "to_status",
            "details",
            "requested_ip",
            "created_at",
        )


class SearchSynonymSerializer(ValidatedProductModelSerializer):
    class Meta:
        model = SearchSynonym
        fields = (
            "id",
            "phrase",
            "alternatives",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class ProductDetailSerializer(SellerProductSerializer):
    images = ProductImageSerializer(many=True, read_only=True)
    specifications = ProductSpecificationSerializer(many=True, read_only=True)
    variants = ProductVariantSerializer(many=True, read_only=True)

    class Meta(SellerProductSerializer.Meta):
        fields = SellerProductSerializer.Meta.fields + (
            "images",
            "specifications",
            "variants",
        )


class PublicProductDetailSerializer(ProductDetailSerializer):
    def to_representation(self, instance):
        from apps.marketplace.editorial import translated_fields

        data = super().to_representation(instance)
        data.update(
            translated_fields(
                instance,
                self.context.get("request"),
                (
                    "name",
                    "short_description",
                    "description",
                    "seo_title",
                    "seo_description",
                ),
            )
        )
        return data

    brand_name = serializers.SerializerMethodField()
    rating_average = serializers.SerializerMethodField()
    rating_count = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_brand_name(self, product):
        return product.brand.name if product.brand_id else None

    @extend_schema_field(serializers.FloatField(allow_null=True))
    def get_rating_average(self, product):
        value = getattr(product, "rating_average", None)
        return round(value, 1) if value is not None else None

    @extend_schema_field(serializers.IntegerField())
    def get_rating_count(self, product):
        return getattr(product, "rating_count", 0) or 0

    specifications = ProductSpecificationSerializer(
        source="public_specifications",
        many=True,
        read_only=True,
    )
    variants = PublicProductVariantSerializer(
        source="public_variants",
        many=True,
        read_only=True,
    )

    class Meta(ProductDetailSerializer.Meta):
        fields = tuple(
            field
            for field in ProductDetailSerializer.Meta.fields
            if field
            not in {
                "seller_email",
                "rejection_reason",
                "submitted_at",
                "reviewed_at",
                "reviewed_by",
            }
        ) + ("brand_name", "rating_average", "rating_count")


class ProductFilterValueSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    value = serializers.CharField()
    label = serializers.CharField()


class ProductAttributeFilterSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    data_type = serializers.CharField()
    values = ProductFilterValueSerializer(many=True)


class ProductFilterBrandSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    slug = serializers.CharField()


class ProductFilterMetadataSerializer(serializers.Serializer):
    category = serializers.CharField()
    minimum_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )
    maximum_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        allow_null=True,
    )
    brands = ProductFilterBrandSerializer(many=True)
    attributes = ProductAttributeFilterSerializer(many=True)
