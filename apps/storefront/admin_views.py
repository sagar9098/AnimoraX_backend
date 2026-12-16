from rest_framework import status
from django.db import transaction
from .homepage_media import retain_homepage_media
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from apps.accounts.permissions import IsAdmin
from apps.catalogue.pagination import CataloguePageNumberPagination

from .models import HomepageSection
from .serializers import AdminHomepageSectionSerializer


class AdminHomepageSectionViewSet(ModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = AdminHomepageSectionSerializer
    pagination_class = CataloguePageNumberPagination
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = ("title", "subtitle")
    ordering_fields = ("sort_order", "created_at", "updated_at")
    ordering = ("sort_order", "created_at")
    queryset = HomepageSection.objects.all()

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page, many=True)
        return self.get_paginated_response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {"status": "success", "data": self.get_serializer(self.get_object()).data}
        )

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        section = serializer.save()
        retain_homepage_media(section, request.user)
        return Response(
            {"status": "success", "data": serializer.data},
            status=status.HTTP_201_CREATED,
        )

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        serializer = self.get_serializer(
            self.get_object(), data=request.data, partial=partial
        )
        serializer.is_valid(raise_exception=True)
        section = serializer.save()
        retain_homepage_media(section, request.user)
        return Response({"status": "success", "data": serializer.data})
