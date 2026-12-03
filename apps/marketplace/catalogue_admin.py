from django.db import transaction
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.accounts.models import User
from apps.common import api_serializers as serializers
from apps.products.models import Product, ProductImage, ProductVariant
from apps.products.serializers import (
    ProductImageSerializer,
    ProductVariantSerializer,
    SellerProductSerializer,
)
from apps.products.services.variants import (
    DuplicateVariantCombination,
    InvalidVariantCombination,
    create_variant,
    update_variant,
)
from apps.products.services.workflow import record_product_event

from .api import AdminResource


class AdminProductSerializer(SellerProductSerializer):
    seller = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active=True, groups__name="seller")
    )

    class Meta(SellerProductSerializer.Meta):
        read_only_fields = tuple(
            field
            for field in SellerProductSerializer.Meta.read_only_fields
            if field != "seller"
        )

    def candidate_overrides(self):
        return {}

    def validate(self, attrs):
        if (
            self.instance
            and "seller" in attrs
            and attrs["seller"].id != self.instance.seller_id
            and self.instance.variants.filter(order_items__isnull=False).exists()
        ):
            raise serializers.ValidationError(
                {"seller": "A product with order history cannot change owner."}
            )
        return super().validate(attrs)


class AdminProductViewSet(AdminResource):
    queryset = Product.objects.select_related(
        "seller", "category", "brand", "base_unit"
    )
    serializer_class = AdminProductSerializer
    search_fields = ("name", "slug", "seller__email")

    def _save(self, serializer, action):
        with transaction.atomic():
            product = serializer.save()
            record_product_event(
                product=product,
                actor=self.request.user,
                action=action,
                requested_ip=self.request.META.get("REMOTE_ADDR"),
                details={"source": "administration"},
            )

    def perform_create(self, serializer):
        self._save(serializer, "create")

    def perform_update(self, serializer):
        self._save(serializer, "update")

    @action(detail=True, methods=("post",))
    def publish(self, request, pk=None, **kwargs):
        from apps.products.services.workflow import _missing_submission_requirements

        with transaction.atomic():
            product = Product.objects.select_for_update().get(pk=self.get_object().pk)
            missing = _missing_submission_requirements(product)
            if missing:
                raise ValidationError({"requirements": missing})
            product.status = "approved"
            product.reviewed_by = request.user
            from django.utils import timezone

            product.reviewed_at = timezone.now()
            product.save(
                update_fields=("status", "reviewed_by", "reviewed_at", "updated_at")
            )
            record_product_event(
                product=product,
                actor=request.user,
                action="approve",
                requested_ip=request.META.get("REMOTE_ADDR"),
            )
        return Response(self.get_serializer(product).data)

    @action(detail=True, methods=("post",))
    def archive(self, request, pk=None, **kwargs):
        product = self.get_object()
        product.status = "archived"
        product.save(update_fields=("status", "updated_at"))
        record_product_event(
            product=product,
            actor=request.user,
            action="archive",
            requested_ip=request.META.get("REMOTE_ADDR"),
        )
        return Response(self.get_serializer(product).data)


class AdminVariantViewSet(AdminResource):
    queryset = ProductVariant.objects.select_related("product")
    serializer_class = ProductVariantSerializer
    search_fields = ("sku", "barcode", "title", "product__name")

    def perform_create(self, serializer):
        data = dict(serializer.validated_data)
        product = data.pop("product")
        attributes = data.pop("attribute_values", [])
        try:
            serializer.instance = create_variant(
                product=product, attribute_values=attributes, variant_data=data
            )
        except (DuplicateVariantCombination, InvalidVariantCombination) as error:
            raise ValidationError(
                "This variant combination or SKU is invalid or already exists."
            ) from error

    def perform_update(self, serializer):
        data = dict(serializer.validated_data)
        product = data.pop("product", serializer.instance.product)
        if product.pk != serializer.instance.product_id:
            raise ValidationError("A variant cannot move to another product.")
        attributes = data.pop("attribute_values", None)
        try:
            serializer.instance = update_variant(
                variant=serializer.instance,
                attribute_values=attributes,
                variant_data=data,
            )
        except (DuplicateVariantCombination, InvalidVariantCombination) as error:
            raise ValidationError(
                "This variant combination or SKU is invalid or already exists."
            ) from error


class AdminImageViewSet(AdminResource):
    queryset = ProductImage.objects.select_related("product", "asset")
    serializer_class = ProductImageSerializer
