from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.mixins import CreateModelMixin
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.accounts.permissions import IsAdmin, IsCustomer, IsSeller
from apps.catalogue.pagination import CataloguePageNumberPagination

from .models import ReturnRequest
from .serializers import (
    IdempotencySerializer,
    RefundProcessSerializer,
    ReturnRequestCreateSerializer,
    ReturnRequestSerializer,
    ReviewSerializer,
)
from .services import (
    ReturnFlowError,
    ReturnUnavailable,
    approve_return,
    create_return_request,
    create_reverse_pickup,
    mark_return_received,
    process_replacement,
    process_return_refund,
    reject_return,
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


def _raise_return_error(error):
    if isinstance(error, ReturnUnavailable):
        exception = APIException(str(error))
        exception.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        raise exception from error
    raise ValidationError({"return": str(error)}) from error


class ReturnQuerysetMixin:
    serializer_class = ReturnRequestSerializer

    def base_queryset(self):
        return ReturnRequest.objects.select_related(
            "order",
            "seller_order__seller",
            "seller_order__warehouse",
            "customer",
            "refund",
        ).prefetch_related(
            "items__order_item",
            "evidence",
            "status_history__actor",
            "reverse_pickup__provider",
            "reverse_pickup__attempts__provider",
        )


class CustomerReturnViewSet(
    ReturnQuerysetMixin,
    SuccessEnvelopeMixin,
    CreateModelMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsCustomer,)
    queryset = ReturnRequest.objects.none()

    def get_queryset(self):
        return self.base_queryset().filter(customer=self.request.user)

    def create(self, request, *args, **kwargs):
        serializer = ReturnRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result, created = create_return_request(
                customer=request.user, **serializer.validated_data
            )
        except ReturnFlowError as error:
            _raise_return_error(error)
        return Response(
            {"status": "success", "data": ReturnRequestSerializer(result).data},
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )


class ReturnReviewActionsMixin:
    @action(detail=True, methods=("post",))
    def approve(self, request, pk=None, **kwargs):
        serializer = ReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = approve_return(
                return_request=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except ReturnFlowError as error:
            _raise_return_error(error)
        return Response({"status": "success", "data": self.get_serializer(result).data})

    @action(detail=True, methods=("post",))
    def reject(self, request, pk=None, **kwargs):
        serializer = ReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result = reject_return(
                return_request=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except ReturnFlowError as error:
            _raise_return_error(error)
        return Response({"status": "success", "data": self.get_serializer(result).data})

    @action(detail=True, methods=("post",), url_path="create-reverse-pickup")
    def create_reverse(self, request, pk=None, **kwargs):
        serializer = IdempotencySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            create_reverse_pickup(
                return_request=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except ReturnFlowError as error:
            _raise_return_error(error)
        result = self.get_queryset().get(pk=pk)
        return Response({"status": "success", "data": self.get_serializer(result).data})

    @action(detail=True, methods=("post",))
    def receive(self, request, pk=None, **kwargs):
        try:
            result = mark_return_received(
                return_request=self.get_object(), actor=request.user
            )
        except ReturnFlowError as error:
            _raise_return_error(error)
        return Response({"status": "success", "data": self.get_serializer(result).data})

    @action(detail=True, methods=("post",), url_path="process-refund")
    def refund(self, request, pk=None, **kwargs):
        serializer = RefundProcessSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result, _ = process_return_refund(
                return_request=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except ReturnFlowError as error:
            _raise_return_error(error)
        return Response({"status": "success", "data": self.get_serializer(result).data})

    @action(detail=True, methods=("post",), url_path="process-replacement")
    def replacement(self, request, pk=None, **kwargs):
        serializer = IdempotencySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            result, _ = process_replacement(
                return_request=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except ReturnFlowError as error:
            _raise_return_error(error)
        return Response({"status": "success", "data": self.get_serializer(result).data})


class SellerReturnViewSet(
    ReturnReviewActionsMixin,
    ReturnQuerysetMixin,
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsSeller,)
    queryset = ReturnRequest.objects.none()

    def get_queryset(self):
        return self.base_queryset().filter(seller_order__seller=self.request.user)


class AdminReturnViewSet(
    ReturnReviewActionsMixin,
    ReturnQuerysetMixin,
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsAdmin,)
    queryset = ReturnRequest.objects.none()

    def get_queryset(self):
        return self.base_queryset()
