import uuid

from django.db import IntegrityError, transaction
from django.db.models import Max, Min, Prefetch, Q
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import IsAdmin, IsSeller
from apps.catalogue.models import Brand, Category, CategoryAttribute
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common.api_cache import cached_read
from apps.common.models import MediaAsset
from apps.common.views import download_media_asset
from apps.inventory.models import Inventory

from .filters import (
    AssistedProductSearchFilter,
    PublicProductFilter,
    StableProductOrderingFilter,
    active_category_descendant_ids,
)
from .models import (
    Product,
    ProductAttributeValue,
    ProductAuditEvent,
    ProductImage,
    ProductVariant,
    SearchQueryEvent,
    SearchSynonym,
)
from .serializers import (
    ProductAuditEventSerializer,
    ProductDetailSerializer,
    ProductFilterMetadataSerializer,
    ProductImageSerializer,
    ProductSpecificationSerializer,
    ProductVariantSerializer,
    PublicProductDetailSerializer,
    SearchSynonymSerializer,
    SellerProductSerializer,
    VariantGenerationRequestSerializer,
)
from .services.ratings import with_public_rating
from .services.search import normalize_query, search_assistance
from .services.variants import (
    DuplicateVariantCombination,
    InvalidVariantCombination,
    create_variant,
    generate_variant_combinations,
    update_variant,
)
from .services.workflow import (
    ProductIncomplete,
    ProductWorkflowConflict,
    editable_by_seller,
    record_product_event,
    review_product,
    submit_product,
)


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(self.get_object()).data,
            }
        )


def _request_ip(request):
    return request.META.get("REMOTE_ADDR")


def _ensure_editable(product, seller):
    if not editable_by_seller(product, seller):
        raise PermissionDenied(
            "Only the owning seller may edit a draft or rejected product."
        )


class SellerProductViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = SellerProductSerializer
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = ("name", "slug", "description", "search_keywords")
    ordering_fields = ("created_at", "updated_at", "name", "status")
    queryset = Product.objects.all()

    def get_queryset(self):
        return Product.objects.filter(seller=self.request.user).select_related(
            "category",
            "brand",
            "base_unit",
            "reviewed_by",
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                product = serializer.save(seller=request.user)
                record_product_event(
                    product=product,
                    actor=request.user,
                    action=ProductAuditEvent.Action.CREATE,
                    requested_ip=_request_ip(request),
                    details={"name": product.name},
                )
        except IntegrityError as error:
            raise ValidationError(
                {"product": "A product with these values already exists."}
            ) from error
        return Response(
            {"status": "success", "data": serializer.data},
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        with transaction.atomic():
            product = get_object_or_404(
                Product.objects.select_for_update(),
                id=kwargs["pk"],
                seller=request.user,
            )
            _ensure_editable(product, request.user)
            serializer = self.get_serializer(
                product,
                data=request.data,
                partial=partial,
            )
            serializer.is_valid(raise_exception=True)
            try:
                product = serializer.save()
            except IntegrityError as error:
                raise ValidationError(
                    {"product": "A product with these values already exists."}
                ) from error
            record_product_event(
                product=product,
                actor=request.user,
                action=ProductAuditEvent.Action.UPDATE,
                requested_ip=_request_ip(request),
                details={"fields": sorted(serializer.validated_data)},
            )
        return Response({"status": "success", "data": serializer.data})

    def destroy(self, request, *args, **kwargs):
        with transaction.atomic():
            product = get_object_or_404(
                Product.objects.select_for_update(),
                id=kwargs["pk"],
                seller=request.user,
            )
            if product.status == Product.Status.PENDING:
                raise PermissionDenied("A pending product cannot be archived.")
            previous_status = product.status
            product.status = Product.Status.ARCHIVED
            product.save(update_fields=("status", "updated_at"))
            record_product_event(
                product=product,
                actor=request.user,
                action=ProductAuditEvent.Action.ARCHIVE,
                requested_ip=_request_ip(request),
                from_status=previous_status,
                to_status=product.status,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=("post",))
    def submit(self, request, pk=None, **kwargs):
        product = self.get_object()
        try:
            product = submit_product(
                product=product,
                seller=request.user,
                requested_ip=_request_ip(request),
            )
        except ProductIncomplete as error:
            raise ValidationError({"product": error.missing}) from error
        except ProductWorkflowConflict as error:
            raise ValidationError(
                {"product": "This product cannot be submitted in its current state."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(product).data,
            }
        )

    @action(
        detail=True,
        methods=("post",),
        url_path="generate-variant-combinations",
    )
    def generate_variant_combinations(self, request, pk=None, **kwargs):
        product = self.get_object()
        _ensure_editable(product, request.user)
        request_serializer = VariantGenerationRequestSerializer(data=request.data)
        request_serializer.is_valid(raise_exception=True)
        data = dict(request_serializer.validated_data)
        groups = data.pop("attribute_value_groups")
        sku_prefix = data.pop("sku_prefix")
        try:
            with transaction.atomic():
                variants = generate_variant_combinations(
                    product=product,
                    attribute_value_groups=groups,
                    sku_prefix=sku_prefix,
                    variant_defaults=data,
                )
                record_product_event(
                    product=product,
                    actor=request.user,
                    action=ProductAuditEvent.Action.UPDATE,
                    requested_ip=_request_ip(request),
                    details={
                        "component": "productvariant",
                        "operation": "generate_combinations",
                        "count": len(variants),
                    },
                )
        except InvalidVariantCombination as error:
            raise ValidationError(error.details) from error
        except DuplicateVariantCombination as error:
            raise ValidationError(
                {"variant": "A generated SKU or combination already exists."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": ProductVariantSerializer(variants, many=True).data,
            },
            status=status.HTTP_201_CREATED,
        )


class SellerOwnedComponentViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsSeller,)
    filter_backends = (OrderingFilter,)
    ordering_fields = ("created_at", "updated_at")
    product_relation = "product"

    def get_queryset(self):
        return self.queryset.filter(product__seller=self.request.user)

    def _product_from_validated_data(self, serializer):
        return serializer.validated_data.get(
            "product",
            serializer.instance.product if serializer.instance else None,
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product = self._product_from_validated_data(serializer)
        _ensure_editable(product, request.user)
        try:
            with transaction.atomic():
                instance = serializer.save()
                record_product_event(
                    product=product,
                    actor=request.user,
                    action=ProductAuditEvent.Action.UPDATE,
                    requested_ip=_request_ip(request),
                    details={
                        "component": instance._meta.model_name,
                        "component_id": str(instance.id),
                        "operation": "create",
                    },
                )
        except IntegrityError as error:
            raise ValidationError(
                {"record": "A conflicting product record already exists."}
            ) from error
        return Response(
            {"status": "success", "data": serializer.data},
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        _ensure_editable(instance.product, request.user)
        serializer = self.get_serializer(
            instance,
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        product = self._product_from_validated_data(serializer)
        _ensure_editable(product, request.user)
        try:
            with transaction.atomic():
                instance = serializer.save()
                record_product_event(
                    product=product,
                    actor=request.user,
                    action=ProductAuditEvent.Action.UPDATE,
                    requested_ip=_request_ip(request),
                    details={
                        "component": instance._meta.model_name,
                        "component_id": str(instance.id),
                        "operation": "update",
                    },
                )
        except IntegrityError as error:
            raise ValidationError(
                {"record": "A conflicting product record already exists."}
            ) from error
        return Response({"status": "success", "data": serializer.data})

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        product = instance.product
        _ensure_editable(product, request.user)
        component_name = instance._meta.model_name
        component_id = str(instance.id)
        with transaction.atomic():
            instance.delete()
            record_product_event(
                product=product,
                actor=request.user,
                action=ProductAuditEvent.Action.UPDATE,
                requested_ip=_request_ip(request),
                details={
                    "component": component_name,
                    "component_id": component_id,
                    "operation": "delete",
                },
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class SellerProductImageViewSet(SellerOwnedComponentViewSet):
    serializer_class = ProductImageSerializer
    queryset = ProductImage.objects.select_related("product", "variant")


class SellerProductSpecificationViewSet(SellerOwnedComponentViewSet):
    serializer_class = ProductSpecificationSerializer
    queryset = ProductAttributeValue.objects.select_related(
        "product",
        "attribute",
        "attribute_value",
        "unit",
    )


class SellerProductVariantViewSet(
    SuccessEnvelopeMixin,
    ModelViewSet,
):
    permission_classes = (IsSeller,)
    serializer_class = ProductVariantSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = ("title", "sku", "barcode")
    ordering_fields = ("created_at", "updated_at", "sku", "selling_price")
    queryset = ProductVariant.objects.all()

    def get_queryset(self):
        return (
            ProductVariant.objects.filter(product__seller=self.request.user)
            .select_related("product")
            .prefetch_related(
                "attribute_assignments__attribute",
                "attribute_assignments__attribute_value",
            )
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        product = data.pop("product")
        attribute_values = data.pop("attribute_values", [])
        _ensure_editable(product, request.user)
        try:
            with transaction.atomic():
                variant = create_variant(
                    product=product,
                    attribute_values=attribute_values,
                    variant_data=data,
                )
                record_product_event(
                    product=product,
                    actor=request.user,
                    action=ProductAuditEvent.Action.UPDATE,
                    requested_ip=_request_ip(request),
                    details={
                        "component": "productvariant",
                        "component_id": str(variant.id),
                        "operation": "create",
                    },
                )
        except InvalidVariantCombination as error:
            raise ValidationError(error.details) from error
        except DuplicateVariantCombination as error:
            raise ValidationError(
                {"variant": "This SKU, barcode, or attribute combination exists."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(variant).data,
            },
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        variant = self.get_object()
        _ensure_editable(variant.product, request.user)
        serializer = self.get_serializer(
            variant,
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        requested_product = data.pop("product", variant.product)
        if requested_product.id != variant.product_id:
            raise ValidationError(
                {"product": "A variant cannot move to another product."}
            )
        attribute_values = data.pop("attribute_values", None)
        try:
            with transaction.atomic():
                variant = update_variant(
                    variant=variant,
                    attribute_values=attribute_values,
                    variant_data=data,
                )
                record_product_event(
                    product=variant.product,
                    actor=request.user,
                    action=ProductAuditEvent.Action.UPDATE,
                    requested_ip=_request_ip(request),
                    details={
                        "component": "productvariant",
                        "component_id": str(variant.id),
                        "operation": "update",
                    },
                )
        except InvalidVariantCombination as error:
            raise ValidationError(error.details) from error
        except DuplicateVariantCombination as error:
            raise ValidationError(
                {"variant": "This SKU, barcode, or attribute combination exists."}
            ) from error
        return Response(
            {"status": "success", "data": self.get_serializer(variant).data}
        )

    def destroy(self, request, *args, **kwargs):
        variant = self.get_object()
        product = variant.product
        _ensure_editable(product, request.user)
        variant_id = str(variant.id)
        with transaction.atomic():
            variant.delete()
            record_product_event(
                product=product,
                actor=request.user,
                action=ProductAuditEvent.Action.UPDATE,
                requested_ip=_request_ip(request),
                details={
                    "component": "productvariant",
                    "component_id": variant_id,
                    "operation": "delete",
                },
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


@cached_read(
    retrieve="product_detail",
    filters="product_filters",
    search_assistance="suggestions",
    recommendations="recommendations",
)
class PublicProductViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = PublicProductDetailSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (
        DjangoFilterBackend,
        AssistedProductSearchFilter,
        StableProductOrderingFilter,
    )
    filterset_class = PublicProductFilter
    search_fields = (
        "name",
        "description",
        "search_keywords",
        "brand__name",
        "category__name",
        "variants__sku",
    )
    ordering_fields = ("created_at", "name", "minimum_price")
    ordering = ("-created_at", "id")
    queryset = (
        with_public_rating(
            Product.objects.filter(
                status=Product.Status.APPROVED, seller__is_active=True
            )
        )
        .annotate(
            minimum_price=Min(
                "variants__selling_price",
                filter=Q(variants__is_active=True),
            )
        )
        .select_related("seller", "category", "brand", "base_unit")
        .prefetch_related(
            "images",
            Prefetch(
                "specifications",
                queryset=ProductAttributeValue.objects.filter(
                    attribute__is_active=True,
                )
                .filter(
                    Q(attribute_value__isnull=True) | Q(attribute_value__is_active=True)
                )
                .select_related("attribute", "attribute_value", "unit"),
                to_attr="public_specifications",
            ),
            Prefetch(
                "variants",
                queryset=ProductVariant.objects.filter(is_active=True)
                .select_related("product")
                .prefetch_related(
                    "attribute_assignments__attribute",
                    "attribute_assignments__attribute_value",
                    Prefetch(
                        "inventory_balances",
                        queryset=Inventory.objects.filter(
                            warehouse__is_active=True
                        ).select_related("warehouse"),
                        to_attr="public_inventory_balances",
                    ),
                ),
                to_attr="public_variants",
            ),
        )
    )

    def get_queryset(self):
        from apps.marketplace.policies import business_settings

        config = business_settings()
        qs = super().get_queryset()
        return (
            qs.filter(seller_id=config.inhouse_seller_id)
            if config.business_model == "single"
            else qs
        )

    def list(self, request, *args, **kwargs):
        from apps.common.api_cache import response_cache

        parent = super().list
        response = response_cache(
            request, lambda: parent(request, *args, **kwargs), "products_list"
        )
        query = normalize_query(request.query_params.get("search"))
        if query:
            payload = response.data.get("data", {})
            count = payload.get("count", 0) if isinstance(payload, dict) else 0
            SearchQueryEvent.objects.create(query=query, results_count=count)
            from apps.marketplace.customer_activity import record_search

            record_search(request.user, query)
        return response

    @action(detail=False, methods=("get",), url_path="search-assistance")
    def search_assistance(self, request, **kwargs):
        return Response(
            {
                "status": "success",
                "data": search_assistance(request.query_params.get("q", "")),
            }
        )

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="category",
                type=str,
                location=OpenApiParameter.QUERY,
                required=True,
                description="Active category slug.",
            )
        ],
        responses=ProductFilterMetadataSerializer,
    )
    @action(detail=False, methods=("get",), url_path="filters")
    def filters(self, request, **kwargs):
        category_slug = request.query_params.get("category", "").strip()
        if not category_slug:
            raise ValidationError({"category": "Category is required."})
        category = get_object_or_404(
            Category,
            slug__iexact=category_slug,
            is_active=True,
        )
        category_ids = active_category_descendant_ids(category)
        products = Product.objects.filter(
            status=Product.Status.APPROVED,
            category_id__in=category_ids,
        )
        prices = products.aggregate(
            minimum_price=Min(
                "variants__selling_price",
                filter=Q(variants__is_active=True),
            ),
            maximum_price=Max(
                "variants__selling_price",
                filter=Q(variants__is_active=True),
            ),
        )
        brands = list(
            Brand.objects.filter(
                is_active=True,
                products__in=products,
            )
            .distinct()
            .values("id", "name", "slug")
        )
        assignments = (
            CategoryAttribute.objects.filter(
                category_id__in=category_ids,
                is_filterable=True,
                attribute__is_active=True,
            )
            .select_related("attribute")
            .prefetch_related("attribute__values")
        )
        attributes = {}
        for assignment in assignments:
            attribute = assignment.attribute
            attributes.setdefault(
                attribute.id,
                {
                    "code": attribute.code,
                    "name": attribute.name,
                    "data_type": attribute.data_type,
                    "values": [
                        {
                            "id": value.id,
                            "value": value.value,
                            "label": value.label or value.value,
                        }
                        for value in attribute.values.all()
                        if value.is_active
                    ],
                },
            )
        data = {
            "category": category.slug,
            **prices,
            "brands": brands,
            "attributes": list(attributes.values()),
        }
        return Response(
            {
                "status": "success",
                "data": ProductFilterMetadataSerializer(data).data,
            }
        )

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="category",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Prefer products in this active category tree.",
            ),
            OpenApiParameter(
                name="product",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Prefer products related to this approved product UUID.",
            ),
            OpenApiParameter(
                name="limit",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Number of products, from 1 through 20.",
            ),
        ],
        responses=PublicProductDetailSerializer(many=True),
    )
    @action(detail=False, methods=("get",), url_path="recommendations")
    def recommendations(self, request, **kwargs):
        try:
            limit = int(request.query_params.get("limit", 12))
        except (TypeError, ValueError) as error:
            raise ValidationError({"limit": "Limit must be an integer."}) from error
        if limit < 1 or limit > 20:
            raise ValidationError({"limit": "Limit must be between 1 and 20."})

        queryset = self.get_queryset()
        product_id = request.query_params.get("product")
        category_slug = request.query_params.get("category", "").strip()
        if product_id:
            try:
                product_id = uuid.UUID(str(product_id))
            except ValueError as error:
                raise NotFound("Product not found.") from error
            product = get_object_or_404(
                Product,
                id=product_id,
                status=Product.Status.APPROVED,
            )
            queryset = queryset.filter(category=product.category).exclude(id=product.id)
        elif category_slug:
            category = get_object_or_404(
                Category,
                slug__iexact=category_slug,
                is_active=True,
            )
            queryset = queryset.filter(
                category_id__in=active_category_descendant_ids(category)
            )
        products = queryset.order_by("-created_at", "id")[:limit]
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(products, many=True).data,
            }
        )


class AdminProductReviewViewSet(
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsAdmin,)
    serializer_class = ProductDetailSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = ("name", "seller__email", "variants__sku")
    ordering_fields = ("created_at", "submitted_at", "reviewed_at", "status")
    queryset = Product.objects.select_related(
        "seller",
        "category",
        "brand",
        "base_unit",
        "reviewed_by",
    ).prefetch_related(
        "images",
        "specifications__attribute",
        "specifications__attribute_value",
        "specifications__unit",
        "variants__attribute_assignments__attribute",
        "variants__attribute_assignments__attribute_value",
    )

    @extend_schema(
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY, 302: None},
        description="Preview a scanned image attached to this product. Requires Admin.",
    )
    @action(
        detail=True,
        methods=("get",),
        url_path=r"images/(?P<image_id>[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})",
    )
    def preview_image(self, request, pk=None, image_id=None, **kwargs):
        try:
            product_id = uuid.UUID(pk)
        except (ValueError, TypeError):
            raise NotFound() from None
        image = get_object_or_404(
            ProductImage.objects.select_related("asset"),
            pk=image_id,
            product_id=product_id,
            asset__status=MediaAsset.Status.CLEAN,
        )
        return download_media_asset(image.asset)

    def _review(self, request, approve):
        from apps.common import api_serializers as serializers

        class ReviewInput(serializers.Serializer):
            reason = serializers.CharField(
                max_length=2000, required=False, default="", allow_blank=True
            )

        form = ReviewInput(data=request.data)
        form.is_valid(raise_exception=True)
        reason = form.validated_data["reason"]
        try:
            product = review_product(
                product=self.get_object(),
                reviewer=request.user,
                approve=approve,
                reason=reason,
                requested_ip=_request_ip(request),
            )
        except ProductWorkflowConflict as error:
            raise ValidationError(
                {
                    "product": (
                        "Only a pending product can be reviewed, and a "
                        "rejection reason is required."
                    )
                }
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(product).data,
            }
        )

    @action(detail=True, methods=("post",))
    def approve(self, request, pk=None, **kwargs):
        return self._review(request, approve=True)

    @action(detail=True, methods=("post",))
    def reject(self, request, pk=None, **kwargs):
        return self._review(request, approve=False)


class AdminProductAuditViewSet(
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsAdmin,)
    serializer_class = ProductAuditEventSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = ("product__name", "actor__email", "action")
    ordering_fields = ("created_at",)
    queryset = ProductAuditEvent.objects.select_related("product", "actor")


class AdminSearchSynonymViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = SearchSynonymSerializer
    queryset = SearchSynonym.objects.all()
