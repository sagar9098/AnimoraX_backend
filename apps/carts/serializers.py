from apps.common import api_serializers as serializers
from apps.products.models import Product, ProductVariant

from .models import CartItem


class CartItemSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()
    variant_title = serializers.CharField(source="variant.title", read_only=True)
    minimum_quantity = serializers.DecimalField(
        source="variant.product.minimum_quantity",
        max_digits=12,
        decimal_places=3,
        read_only=True,
    )
    quantity_step = serializers.DecimalField(
        source="variant.product.quantity_step",
        max_digits=12,
        decimal_places=3,
        read_only=True,
    )
    maximum_quantity = serializers.DecimalField(
        source="variant.product.maximum_quantity",
        max_digits=12,
        decimal_places=3,
        read_only=True,
        allow_null=True,
    )

    def get_image_url(self, item):
        images = list(item.variant.product.images.all())
        image = next(
            (image for image in images if image.variant_id == item.variant_id), None
        ) or next(
            (image for image in images if image.is_primary),
            images[0] if images else None,
        )
        if image is None:
            return ""
        return (
            f"/api/backend/uploads/{image.asset_id}/download/"
            if image.asset_id
            else image.image_url
        )

    product_id = serializers.UUIDField(source="variant.product_id", read_only=True)
    product_name = serializers.CharField(
        source="variant.product.name",
        read_only=True,
    )
    sku = serializers.CharField(source="variant.sku", read_only=True)
    unit_price = serializers.DecimalField(
        source="variant.selling_price",
        max_digits=12,
        decimal_places=2,
        read_only=True,
    )

    class Meta:
        model = CartItem
        fields = (
            "id",
            "variant",
            "product_id",
            "product_name",
            "sku",
            "quantity",
            "saved_for_later",
            "unit_price",
            "image_url",
            "variant_title",
            "minimum_quantity",
            "maximum_quantity",
            "quantity_step",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class AddCartItemSerializer(serializers.Serializer):
    variant = serializers.PrimaryKeyRelatedField(
        queryset=ProductVariant.objects.filter(
            is_active=True,
            product__status=Product.Status.APPROVED,
        ).select_related("product__base_unit")
    )
    quantity = serializers.DecimalField(max_digits=12, decimal_places=3)
    saved_for_later = serializers.BooleanField(default=False)


class UpdateCartItemSerializer(serializers.Serializer):
    quantity = serializers.DecimalField(
        max_digits=12,
        decimal_places=3,
        required=False,
    )
    saved_for_later = serializers.BooleanField(required=False)

    def validate(self, attributes):
        if not attributes:
            raise serializers.ValidationError("Supply quantity or saved_for_later.")
        return attributes


class CouponRequestSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=64)


class CartMergeSerializer(serializers.Serializer):
    guest_token = serializers.CharField(min_length=20, max_length=200)


class CartSessionSerializer(serializers.Serializer):
    cart_id = serializers.UUIDField()
    guest_token = serializers.CharField(allow_null=True)
    owner_type = serializers.ChoiceField(choices=("guest", "customer"))


class AppliedPromotionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    amount = serializers.DecimalField(max_digits=14, decimal_places=2)


class CartPriceLineSerializer(serializers.Serializer):
    item_id = serializers.UUIDField()
    unit_price = serializers.DecimalField(max_digits=12, decimal_places=2)
    subtotal = serializers.DecimalField(max_digits=14, decimal_places=2)
    promotion_discount = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
    )
    coupon_discount = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
    )
    tax = serializers.DecimalField(max_digits=14, decimal_places=2)
    total = serializers.DecimalField(max_digits=14, decimal_places=2)
    applied_promotions = AppliedPromotionSerializer(many=True)


class CartPriceSerializer(serializers.Serializer):
    currency = serializers.CharField()
    subtotal = serializers.DecimalField(max_digits=14, decimal_places=2)
    item_discount = serializers.DecimalField(max_digits=14, decimal_places=2)
    coupon_discount = serializers.DecimalField(max_digits=14, decimal_places=2)
    total_discount = serializers.DecimalField(max_digits=14, decimal_places=2)
    tax = serializers.DecimalField(max_digits=14, decimal_places=2)
    grand_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    lines = CartPriceLineSerializer(many=True)


class CartSummarySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.CharField()
    currency = serializers.CharField()
    coupon = serializers.CharField(allow_null=True)
    items = CartItemSerializer(many=True)
    saved_for_later = CartItemSerializer(many=True)
    pricing = CartPriceSerializer()
