"""Small, owner-scoped product thumbnails for staff interfaces."""

from uuid import UUID

from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.common.views import download_media_asset
from apps.orders.models import OrderItem
from apps.products.models import Product, ProductImage, ProductVariant

from .api import EnvelopeMixin


class PreviewRequest(serializers.Serializer):
    references = serializers.ListField(
        child=serializers.CharField(max_length=140), min_length=1, max_length=100
    )

    def validate_references(self, values):
        for value in values:
            if value.startswith("sku:") and value[4:]:
                continue
            try:
                UUID(value)
            except (ValueError, TypeError, AttributeError):
                raise serializers.ValidationError(
                    "Use product/variant IDs or sku: references."
                ) from None
        return list(dict.fromkeys(values))


def owned_products(request, view):
    products = Product.objects.all()
    return (
        products
        if IsAdmin().has_permission(request, view)
        else products.filter(seller=request.user)
    )


class ProductPreviewsView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = PreviewRequest

    def post(self, request):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        references = form.validated_data["references"]
        ids = [value for value in references if not value.startswith("sku:")]
        skus = [value[4:] for value in references if value.startswith("sku:")]
        owned = owned_products(request, self)
        variants = list(
            ProductVariant.objects.filter(
                Q(pk__in=ids) | Q(sku__in=skus), product__in=owned
            ).values("id", "product_id", "sku")
        )
        order_items = list(
            OrderItem.objects.filter(pk__in=ids, product__in=owned).values(
                "id", "product_id", "variant_id"
            )
        )
        product_ids = (
            set(ids)
            | {row["product_id"] for row in variants}
            | {row["product_id"] for row in order_items}
        )
        products = {
            str(product.pk): product
            for product in owned.filter(pk__in=product_ids).prefetch_related(
                Prefetch(
                    "images",
                    queryset=ProductImage.objects.filter(
                        Q(asset__isnull=True) | Q(asset__status="clean")
                    ).order_by("-is_primary", "sort_order", "pk"),
                )
            )
        }
        by_reference = {str(row["id"]): row for row in variants}
        by_reference.update({f"sku:{row['sku']}": row for row in variants})
        by_reference.update({str(row["id"]): row for row in order_items})
        result = {}
        for reference in references:
            row = by_reference.get(reference, {})
            product = products.get(str(row.get("product_id", reference)))
            if not product:
                result[reference] = None
                continue
            images = list(product.images.all())
            variant_id = row.get("variant_id", row.get("id"))
            image = (
                next(
                    (image for image in images if image.variant_id == variant_id), None
                )
                or next((image for image in images if image.variant_id is None), None)
                or next(iter(images), None)
            )
            image_url = None
            if image:
                image_url = (
                    f"/api/backend/marketplace/product-previews/{product.pk}/images/{image.pk}/"
                    if image.asset_id
                    else image.image_url
                )
            result[reference] = {
                "product": str(product.pk),
                "name": product.name,
                "sku": row.get("sku", ""),
                "image_url": image_url,
            }
        return Response(result, headers={"Cache-Control": "private, no-store"})


class ProductPreviewImageView(GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)

    def get(self, request, product_id, image_id):
        image = get_object_or_404(
            ProductImage.objects.select_related("asset"),
            pk=image_id,
            product_id=product_id,
            product__in=owned_products(request, self),
            asset__status="clean",
        )
        response = download_media_asset(image.asset)
        response["Cache-Control"] = "private, no-store"
        return response
