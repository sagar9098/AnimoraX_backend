from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import DecimalField, F, Prefetch, Sum
from django.db.models.functions import Coalesce
from drf_spectacular.utils import extend_schema_field

from apps.catalogue.models import Brand, Category
from apps.common import api_serializers as serializers
from apps.inventory.models import Inventory
from apps.products.models import Product, ProductVariant
from apps.products.services.ratings import with_public_rating

from .models import HomepageSection, RecentlyViewed, WishlistItem


class ProductCardSerializer(serializers.ModelSerializer):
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

    primary_image_url = serializers.SerializerMethodField()
    minimum_price = serializers.SerializerMethodField()
    minimum_mrp = serializers.SerializerMethodField()
    available_quantity = serializers.SerializerMethodField()
    is_in_stock = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            "id",
            "name",
            "slug",
            "short_description",
            "category",
            "brand",
            "primary_image_url",
            "minimum_price",
            "minimum_mrp",
            "available_quantity",
            "is_in_stock",
            "brand_name",
            "rating_average",
            "rating_count",
        )

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_primary_image_url(self, product):
        images = list(product.images.all())
        image = next(
            (image for image in images if image.is_primary),
            images[0] if images else None,
        )
        if image and image.asset_id:
            return f"/api/backend/uploads/{image.asset_id}/download/"
        return image.image_url if image else None

    @extend_schema_field(
        serializers.DecimalField(
            max_digits=12,
            decimal_places=2,
            allow_null=True,
        )
    )
    def get_minimum_price(self, product):
        prices = [
            variant.selling_price
            for variant in (
                product.card_variants
                if hasattr(product, "card_variants")
                else product.variants.all()
            )
            if variant.is_active
        ]
        return min(prices) if prices else None

    @extend_schema_field(
        serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    )
    def get_minimum_mrp(self, product):
        variants = (
            product.card_variants
            if hasattr(product, "card_variants")
            else [variant for variant in product.variants.all() if variant.is_active]
        )
        cheapest = min(
            variants, key=lambda variant: variant.selling_price, default=None
        )
        return cheapest.mrp if cheapest else None

    @extend_schema_field(serializers.DecimalField(max_digits=15, decimal_places=3))
    def get_available_quantity(self, product):
        if hasattr(product, "card_variants"):
            return sum(
                (
                    balance.on_hand_quantity - balance.reserved_quantity
                    for variant in product.card_variants
                    for balance in variant.card_inventory
                ),
                Decimal("0.000"),
            )
        result = product.variants.filter(
            is_active=True,
            inventory_balances__warehouse__is_active=True,
        ).aggregate(
            quantity=Coalesce(
                Sum(
                    F("inventory_balances__on_hand_quantity")
                    - F("inventory_balances__reserved_quantity")
                ),
                0,
                output_field=DecimalField(max_digits=15, decimal_places=3),
            )
        )
        return result["quantity"]

    @extend_schema_field(serializers.BooleanField())
    def get_is_in_stock(self, product):
        if hasattr(product, "card_variants"):
            return self.get_available_quantity(product) > 0 or any(
                balance.allow_backorder
                for variant in product.card_variants
                for balance in variant.card_inventory
            )
        return (
            self.get_available_quantity(product) > 0
            or product.variants.filter(
                is_active=True,
                inventory_balances__warehouse__is_active=True,
                inventory_balances__allow_backorder=True,
            ).exists()
        )


class HomepageSectionSerializer(serializers.ModelSerializer):
    resolved_items = serializers.SerializerMethodField()

    class Meta:
        model = HomepageSection
        fields = (
            "id",
            "section_type",
            "title",
            "subtitle",
            "layout",
            "content_source",
            "configuration",
            "resolved_items",
            "item_limit",
            "sort_order",
            "audience",
            "platform",
        )

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_resolved_items(self, section):
        source = section.content_source or {}
        if section.section_type == HomepageSection.Type.CATEGORY_GRID:
            if section.configuration.get("items"):
                return section.configuration["items"][: section.item_limit]
            categories = Category.objects.filter(is_active=True)
            slugs = source.get("slugs")
            if isinstance(slugs, list) and slugs:
                categories = categories.filter(slug__in=slugs)
            return list(
                categories.order_by("sort_order", "name").values(
                    "id", "name", "slug", "description", "image_url"
                )[: section.item_limit]
            )
        if section.section_type == HomepageSection.Type.TOP_BRANDS:
            if section.configuration.get("items"):
                return section.configuration["items"][: section.item_limit]
            brands = Brand.objects.filter(is_active=True)
            slugs = source.get("slugs")
            if isinstance(slugs, list) and slugs:
                brands = brands.filter(slug__in=slugs)
            return list(
                brands.order_by("sort_order", "name").values(
                    "id", "name", "slug", "description", "logo_url"
                )[: section.item_limit]
            )
        if section.section_type == HomepageSection.Type.RECENTLY_VIEWED:
            request = self.context.get("request")
            user = getattr(request, "user", None)
            if not user or not user.is_authenticated:
                return []
            viewed = (
                RecentlyViewed.objects.filter(
                    user=user,
                    product__status=Product.Status.APPROVED,
                )
                .select_related("product__category", "product__brand")[
                    : section.item_limit
                ]
            )
            product_ids = [row.product_id for row in viewed]
            positions = {
                product_id: index for index, product_id in enumerate(product_ids)
            }
            products = list(
                with_public_rating(
                    Product.objects.filter(pk__in=product_ids).select_related(
                        "category", "brand"
                    ).prefetch_related("images", "variants")
                )
            )
            products.sort(key=lambda product: positions[product.pk])
            return ProductCardSerializer(
                products, many=True, context=self.context
            ).data
        product_sections = {
            HomepageSection.Type.PRODUCT_CAROUSEL,
            HomepageSection.Type.PRODUCT_GRID,
            HomepageSection.Type.FLASH_SALE,
            HomepageSection.Type.BEST_SELLERS,
            HomepageSection.Type.NEW_ARRIVALS,
            HomepageSection.Type.RECOMMENDED,
            HomepageSection.Type.RECENTLY_VIEWED,
        }
        if section.section_type not in product_sections:
            items = section.configuration.get("items", [])
            return items[: section.item_limit] if isinstance(items, list) else []

        products = Product.objects.filter(status=Product.Status.APPROVED)
        category_slug = source.get("category_slug")
        brand_slug = source.get("brand_slug")
        product_ids = source.get("product_ids")
        if isinstance(category_slug, str) and category_slug:
            products = products.filter(category__slug=category_slug)
        if isinstance(brand_slug, str) and brand_slug:
            products = products.filter(brand__slug=brand_slug)
        if isinstance(product_ids, list) and product_ids:
            products = products.filter(id__in=product_ids)
        ordering = source.get("ordering", "-created_at")
        if ordering not in {"name", "-name", "created_at", "-created_at"}:
            ordering = "-created_at"
        products = (
            with_public_rating(products)
            .select_related("category", "brand")
            .prefetch_related(
                "images",
                Prefetch(
                    "variants",
                    queryset=ProductVariant.objects.filter(
                        is_active=True
                    ).prefetch_related(
                        Prefetch(
                            "inventory_balances",
                            queryset=Inventory.objects.filter(
                                warehouse__is_active=True
                            ),
                            to_attr="card_inventory",
                        )
                    ),
                    to_attr="card_variants",
                ),
            )
            .order_by(ordering)[: section.item_limit]
        )
        return ProductCardSerializer(products, many=True).data


class AdminHomepageSectionSerializer(serializers.ModelSerializer):
    def validate_configuration(self, value):
        from .composition import validate_composition

        return validate_composition(value)

    def validate_content_source(self, value):
        from uuid import UUID

        if not isinstance(value, dict):
            raise serializers.ValidationError("Enter a content source object.")
        for key in ("slugs", "product_ids"):
            if key in value and (
                not isinstance(value[key], list)
                or len(value[key]) > 100
                or any(not isinstance(item, str) for item in value[key])
            ):
                raise serializers.ValidationError(
                    f"{key} must contain at most 100 text values."
                )
        try:
            for product_id in value.get("product_ids", []):
                UUID(product_id)
        except (ValueError, TypeError, AttributeError):
            raise serializers.ValidationError(
                "Selected products must have valid UUIDs."
            ) from None
        for key in ("category_slug", "brand_slug", "ordering"):
            if key in value and (
                not isinstance(value[key], str) or len(value[key]) > 180
            ):
                raise serializers.ValidationError(f"Invalid {key}.")
        return value

    class Meta:
        model = HomepageSection
        fields = (
            "id",
            "section_type",
            "title",
            "subtitle",
            "layout",
            "content_source",
            "configuration",
            "item_limit",
            "sort_order",
            "starts_at",
            "ends_at",
            "audience",
            "platform",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate(self, attributes):
        starts_at = attributes.get(
            "starts_at", self.instance.starts_at if self.instance else None
        )
        ends_at = attributes.get(
            "ends_at", self.instance.ends_at if self.instance else None
        )
        if starts_at and ends_at and ends_at < starts_at:
            raise serializers.ValidationError(
                {"ends_at": "The end time cannot be before the start time."}
            )
        return attributes


class WishlistItemSerializer(serializers.ModelSerializer):
    product = serializers.PrimaryKeyRelatedField(
        queryset=with_public_rating(
            Product.objects.filter(status=Product.Status.APPROVED)
        )
    )
    preferred_variant = serializers.PrimaryKeyRelatedField(
        queryset=ProductVariant.objects.filter(
            is_active=True,
            product__status=Product.Status.APPROVED,
        ),
        required=False,
        allow_null=True,
    )
    product_detail = ProductCardSerializer(source="product", read_only=True)

    class Meta:
        model = WishlistItem
        fields = (
            "id",
            "product",
            "preferred_variant",
            "product_detail",
            "created_at",
        )
        read_only_fields = ("id", "created_at")

    def validate(self, attributes):
        candidate = WishlistItem(
            wishlist=getattr(self.instance, "wishlist", None),
            product=attributes.get(
                "product",
                self.instance.product if self.instance else None,
            ),
            preferred_variant=attributes.get(
                "preferred_variant",
                self.instance.preferred_variant if self.instance else None,
            ),
        )
        try:
            candidate.full_clean(
                exclude=("wishlist",),
                validate_constraints=False,
            )
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error
        return attributes


class RecentlyViewedSerializer(serializers.ModelSerializer):
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(status=Product.Status.APPROVED)
    )
    product_detail = ProductCardSerializer(source="product", read_only=True)

    class Meta:
        model = RecentlyViewed
        fields = ("id", "product", "product_detail", "viewed_at")
        read_only_fields = ("id", "viewed_at")
