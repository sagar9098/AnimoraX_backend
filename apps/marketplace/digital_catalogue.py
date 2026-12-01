from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.common.media import claim_media_assets

from .api import AdminResource
from .models import (
    DigitalCreator,
    DigitalOrderFile,
    DigitalProductMetadata,
    PublishingHouse,
)


class DigitalAccess:
    def get_permissions(self):
        permission = (
            IsAdmin
            if self.request.path.startswith("/api/v1/admin/")
            else IsSellerOrAdmin
        )
        return [permission()]


class CreatorSerializer(serializers.ModelSerializer):
    class Meta:
        model = DigitalCreator
        fields = "__all__"
        extra_kwargs = {"seller": {"required": False}}
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        request = self.context["request"]
        owner = attrs.get("seller", getattr(self.instance, "seller", request.user))
        if not IsAdmin().has_permission(request, self.context["view"]):
            if owner.pk != request.user.pk:
                raise PermissionDenied("Use your own store.")
        if self.instance and owner.pk != self.instance.seller_id:
            raise ValidationError("Creators cannot move between stores.")
        attrs["seller"] = owner
        return attrs


class PublisherSerializer(serializers.ModelSerializer):
    class Meta(CreatorSerializer.Meta):
        model = PublishingHouse


class CreatorViewSet(DigitalAccess, AdminResource):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = CreatorSerializer
    model = DigitalCreator
    search_fields = ("name",)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.model.objects.none()
        qs = self.model.objects.all()
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(seller=self.request.user)
        )

    def perform_create(self, serializer):
        serializer.save()


class PublisherViewSet(CreatorViewSet):
    serializer_class = PublisherSerializer
    model = PublishingHouse


class DigitalMetadataSerializer(serializers.ModelSerializer):
    class Meta:
        model = DigitalProductMetadata
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        product = attrs.get("product", getattr(self.instance, "product", None))
        if product.seller_id != self.context[
            "request"
        ].user.pk and not IsAdmin().has_permission(
            self.context["request"], self.context["view"]
        ):
            raise PermissionDenied("Choose your own product.")
        for field in ("authors", "publishing_houses"):
            if any(row.seller_id != product.seller_id for row in attrs.get(field, [])):
                raise ValidationError(
                    {field: "Choose records belonging to the product's store."}
                )
        if self.instance and self.instance.product_id != product.pk:
            raise ValidationError("Metadata cannot move between products.")
        return attrs


class DigitalMetadataViewSet(DigitalAccess, AdminResource):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = DigitalMetadataSerializer
    search_fields = ("product__name", "isbn")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DigitalProductMetadata.objects.none()
        qs = DigitalProductMetadata.objects.prefetch_related(
            "authors", "publishing_houses"
        )
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(product__seller=self.request.user)
        )


class DigitalOrderFileSerializer(serializers.ModelSerializer):
    class Meta:
        model = DigitalOrderFile
        fields = "__all__"
        read_only_fields = ("assigned_by", "created_at", "updated_at")

    def validate(self, attrs):
        item = attrs.get("order_item", getattr(self.instance, "order_item", None))
        asset = attrs.get("asset", getattr(self.instance, "asset", None))
        user = self.context["request"].user
        if item.seller_order.seller_id != user.pk and not IsAdmin().has_permission(
            self.context["request"], self.context["view"]
        ):
            raise PermissionDenied("Choose your own sold product.")
        if asset.owner_id not in {user.pk, item.seller_order.seller_id}:
            raise PermissionDenied(
                "Use a file uploaded by this store or this administrator."
            )
        if not item.variant_id or item.variant.requires_shipping:
            raise ValidationError("Assign files only to a digital order item.")
        if asset.purpose != "digital_product" or asset.status != "clean":
            raise ValidationError("Upload and scan a digital product file first.")
        if self.instance and item.pk != self.instance.order_item_id:
            raise ValidationError("An assigned file cannot move to another order item.")
        return attrs


class DigitalOrderFileViewSet(DigitalAccess, AdminResource):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = DigitalOrderFileSerializer
    http_method_names = ("get", "post", "patch", "head", "options")

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DigitalOrderFile.objects.none()
        qs = DigitalOrderFile.objects.all()
        return (
            qs
            if IsAdmin().has_permission(self.request, self)
            else qs.filter(order_item__seller_order__seller=self.request.user)
        )

    def save_file(self, serializer):
        with transaction.atomic():
            asset = serializer.validated_data.get(
                "asset", getattr(serializer.instance, "asset", None)
            )
            item = serializer.validated_data.get(
                "order_item", getattr(serializer.instance, "order_item", None)
            )
            if not serializer.instance or asset.pk != serializer.instance.asset_id:
                claim_media_assets(
                    owner=asset.owner,
                    asset_ids=[asset.pk],
                    purpose="digital_product",
                    claim_type="digital_order_file",
                    claim_id=item.pk,
                )
            serializer.save(assigned_by=self.request.user)

    def perform_create(self, serializer):
        self.save_file(serializer)

    def perform_update(self, serializer):
        self.save_file(serializer)
