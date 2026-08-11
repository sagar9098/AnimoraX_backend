from django.conf import settings
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .cache import CATEGORY_TREE_CACHE_KEY
from .models import (
    Attribute,
    Brand,
    Category,
    CategoryAttribute,
    ReturnPolicy,
    TaxCategory,
    Unit,
)
from .pagination import CataloguePageNumberPagination
from .serializers import (
    AttributeSerializer,
    BrandSerializer,
    CategoryAttributeSerializer,
    CategorySchemaResponseSerializer,
    CategorySummarySerializer,
    CategoryTreeResponseSerializer,
    ReturnPolicySerializer,
    TaxCategorySerializer,
    UnitSerializer,
)
from .services.category_tree import build_active_category_tree


class PublicCatalogueListView(ListAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    pagination_class = CataloguePageNumberPagination


class BrandListView(PublicCatalogueListView):
    serializer_class = BrandSerializer
    queryset = Brand.objects.filter(is_active=True)


class UnitListView(PublicCatalogueListView):
    serializer_class = UnitSerializer
    queryset = Unit.objects.filter(is_active=True)


class AttributeListView(PublicCatalogueListView):
    serializer_class = AttributeSerializer
    queryset = Attribute.objects.filter(is_active=True).prefetch_related("values")


class TaxCategoryListView(PublicCatalogueListView):
    serializer_class = TaxCategorySerializer
    queryset = TaxCategory.objects.filter(is_active=True)


class ReturnPolicyListView(PublicCatalogueListView):
    serializer_class = ReturnPolicySerializer
    queryset = ReturnPolicy.objects.filter(is_active=True)


class CategoryTreeView(GenericAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CategoryTreeResponseSerializer

    @extend_schema(responses=CategoryTreeResponseSerializer)
    def get(self, request):
        categories = cache.get(CATEGORY_TREE_CACHE_KEY)
        if categories is None:
            categories = build_active_category_tree()
            cache.set(
                CATEGORY_TREE_CACHE_KEY,
                categories,
                timeout=getattr(settings, "PUBLIC_CACHE_TIMEOUT", 300),
            )
        return Response(
            {
                "status": "success",
                "data": {"categories": categories},
            }
        )


class CategorySchemaView(GenericAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CategorySchemaResponseSerializer

    @extend_schema(responses=CategorySchemaResponseSerializer)
    def get(self, request, slug):
        category = get_object_or_404(Category, slug=slug, is_active=True)
        assignments = (
            CategoryAttribute.objects.filter(
                category=category,
                attribute__is_active=True,
            )
            .select_related("attribute", "unit")
            .prefetch_related("attribute__values")
        )
        return Response(
            {
                "status": "success",
                "data": {
                    "category": CategorySummarySerializer(category).data,
                    "attributes": CategoryAttributeSerializer(
                        assignments,
                        many=True,
                    ).data,
                },
            }
        )
