from django.db import IntegrityError, transaction
from rest_framework import mixins, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet, ModelViewSet

from apps.accounts.permissions import IsCustomer
from apps.catalogue.pagination import CataloguePageNumberPagination

from .models import Address, CheckoutQuote
from .serializers import (
    AddressSerializer,
    CheckoutQuoteRequestSerializer,
    CheckoutQuoteSerializer,
)
from .services.quote import (
    CheckoutError,
    CheckoutOwnershipError,
    create_checkout_quote,
)


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page or queryset, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(self.get_object()).data,
            }
        )


class AddressViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsCustomer,)
    serializer_class = AddressSerializer
    queryset = Address.objects.none()

    def get_queryset(self):
        return Address.objects.filter(user=self.request.user)

    def _save(self, serializer):
        with transaction.atomic():
            addresses = Address.objects.select_for_update().filter(
                user=self.request.user
            )
            default = serializer.validated_data.get(
                "is_default",
                serializer.instance.is_default if serializer.instance else False,
            )
            if serializer.instance is None and not addresses.exists():
                default = True
            if default:
                addresses.exclude(
                    pk=serializer.instance.pk if serializer.instance else None
                ).update(is_default=False)
            return serializer.save(user=self.request.user, is_default=default)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            address = self._save(serializer)
        except IntegrityError as error:
            raise ValidationError(
                {"address": "A conflicting default address exists."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(address).data,
            },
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
        address = self._save(serializer)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(address).data,
            }
        )


class CheckoutQuoteViewSet(
    SuccessEnvelopeMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    GenericViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = CheckoutQuoteSerializer
    queryset = CheckoutQuote.objects.none()

    def get_queryset(self):
        return CheckoutQuote.objects.filter(user=self.request.user).prefetch_related(
            "seller_quotes__seller",
            "seller_quotes__warehouse",
            "seller_quotes__shipping_quote__provider",
        )

    def create(self, request, *args, **kwargs):
        request_serializer = CheckoutQuoteRequestSerializer(
            data=request.data,
            context={"request": request},
        )
        request_serializer.is_valid(raise_exception=True)
        try:
            quote = create_checkout_quote(
                user=request.user,
                cart=request_serializer.active_cart(),
                **request_serializer.validated_data,
            )
        except CheckoutOwnershipError as error:
            raise PermissionDenied(str(error)) from error
        except CheckoutError as error:
            raise ValidationError({"checkout": str(error)}) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(quote).data,
            },
            status=status.HTTP_201_CREATED,
        )
