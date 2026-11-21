from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import IsAdmin

from .admin_serializers import (
    AdminAttributeSerializer,
    AdminAttributeValueSerializer,
    AdminBrandSerializer,
    AdminCategoryAttributeSerializer,
    AdminCategorySerializer,
    AdminReturnPolicySerializer,
    AdminTaxCategorySerializer,
    AdminTaxRuleSerializer,
    AdminUnitSerializer,
    CatalogueAuditEventSerializer,
)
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
from .pagination import CataloguePageNumberPagination
from .services.audit import (
    CatalogueMutationConflict,
    create_catalogue_record,
    remove_catalogue_record,
    update_catalogue_record,
)


class CatalogueMutationViewSet(ModelViewSet):
    permission_classes = (IsAdmin,)
    pagination_class = CataloguePageNumberPagination
    filter_backends = (SearchFilter, OrderingFilter)
    ordering_fields = ("created_at", "updated_at")

    def _mutation_context(self):
        return {
            "actor": self.request.user,
            "requested_ip": self.request.META.get("REMOTE_ADDR"),
        }

    def _raise_conflict(self, error):
        raise ValidationError(
            {"record": "A catalogue record with these values already exists."}
        ) from error

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        serializer = self.get_serializer(self.get_object())
        return Response({"status": "success", "data": serializer.data})

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            create_catalogue_record(
                serializer=serializer,
                **self._mutation_context(),
            )
        except CatalogueMutationConflict as error:
            self._raise_conflict(error)
        return Response(
            {"status": "success", "data": serializer.data},
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        serializer = self.get_serializer(
            self.get_object(),
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        try:
            update_catalogue_record(
                serializer=serializer,
                **self._mutation_context(),
            )
        except CatalogueMutationConflict as error:
            self._raise_conflict(error)
        return Response({"status": "success", "data": serializer.data})

    def destroy(self, request, *args, **kwargs):
        try:
            remove_catalogue_record(
                instance=self.get_object(),
                **self._mutation_context(),
            )
        except CatalogueMutationConflict as error:
            self._raise_conflict(error)
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminCategoryViewSet(CatalogueMutationViewSet):
    serializer_class = AdminCategorySerializer
    queryset = Category.objects.select_related(
        "parent",
        "tax_category",
        "return_policy",
    )
    search_fields = ("name", "slug", "description")


class AdminBrandViewSet(CatalogueMutationViewSet):
    serializer_class = AdminBrandSerializer
    queryset = Brand.objects.all()
    search_fields = ("name", "slug", "description")


class AdminUnitViewSet(CatalogueMutationViewSet):
    serializer_class = AdminUnitSerializer
    queryset = Unit.objects.all()
    search_fields = ("name", "code", "symbol")


class AdminAttributeViewSet(CatalogueMutationViewSet):
    serializer_class = AdminAttributeSerializer
    queryset = Attribute.objects.all()
    search_fields = ("name", "code", "description")


class AdminAttributeValueViewSet(CatalogueMutationViewSet):
    serializer_class = AdminAttributeValueSerializer
    queryset = AttributeValue.objects.select_related("attribute")
    search_fields = ("value", "label", "attribute__name")


class AdminCategoryAttributeViewSet(CatalogueMutationViewSet):
    serializer_class = AdminCategoryAttributeSerializer
    queryset = CategoryAttribute.objects.select_related(
        "category",
        "attribute",
        "unit",
    )
    search_fields = ("category__name", "attribute__name")


class AdminTaxCategoryViewSet(CatalogueMutationViewSet):
    serializer_class = AdminTaxCategorySerializer
    queryset = TaxCategory.objects.all()
    search_fields = ("name", "code", "description")


class AdminTaxRuleViewSet(CatalogueMutationViewSet):
    serializer_class = AdminTaxRuleSerializer
    queryset = TaxRule.objects.select_related("tax_category")
    search_fields = ("tax_category__name", "country_code", "state", "note")


class AdminReturnPolicyViewSet(CatalogueMutationViewSet):
    serializer_class = AdminReturnPolicySerializer
    queryset = ReturnPolicy.objects.all()
    search_fields = ("name", "code", "description")


class CatalogueAuditEventViewSet(ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = CatalogueAuditEventSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (SearchFilter, OrderingFilter)
    queryset = CatalogueAuditEvent.objects.select_related("actor")
    search_fields = ("entity_type", "entity_label", "actor__email")
    ordering_fields = ("created_at",)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        serializer = self.get_serializer(self.get_object())
        return Response({"status": "success", "data": serializer.data})
