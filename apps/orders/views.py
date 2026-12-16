from apps.orders.client_context import request_client
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.accounts.permissions import IsCustomer, IsSeller
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers

from .models import Order, OrderStatus, SellerOrder
from .serializers import (
    OrderCancellationSerializer,
    OrderCreateSerializer,
    OrderSerializer,
    SellerOrderSerializer,
)
from .services.cancellation import OrderCancellationError, cancel_customer_order
from .services.creation import (
    CheckoutQuoteConflict,
    OrderCreationError,
    OrderIdempotencyConflict,
    create_order_from_quote,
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


class CustomerOrderViewSet(
    SuccessEnvelopeMixin,
    mixins.CreateModelMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = OrderSerializer
    queryset = Order.objects.none()

    def get_queryset(self):
        return (
            Order.objects.filter(user=self.request.user)
            .select_related("checkout_quote", "payment")
            .prefetch_related(
                "status_history",
                "seller_orders__seller",
                "seller_orders__warehouse",
                "seller_orders__items",
                "seller_orders__status_history",
                "seller_orders__shipments__provider",
                "seller_orders__shipments__tracking_events",
            )
        )

    def create(self, request, *args, **kwargs):
        serializer = OrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            order, created = create_order_from_quote(
                client_context=request_client(request),
                user=request.user,
                quote_id=serializer.validated_data["checkout_quote"],
                idempotency_key=serializer.validated_data["idempotency_key"],
            )
        except OrderIdempotencyConflict as error:
            raise PermissionDenied(str(error)) from error
        except (CheckoutQuoteConflict, OrderCreationError) as error:
            raise ValidationError({"order": str(error)}) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(order).data,
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )

    @action(detail=True, methods=("post",))
    def cancel(self, request, pk=None, **kwargs):
        serializer = OrderCancellationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            cancel_customer_order(
                user=request.user,
                order_id=pk,
                reason=serializer.validated_data["reason"],
            )
        except OrderCancellationError as error:
            raise ValidationError({"order": str(error)}) from error
        order = self.get_queryset().get(pk=pk)
        return Response({"status": "success", "data": self.get_serializer(order).data})


class SellerOrderViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = SellerOrderSerializer
    queryset = SellerOrder.objects.none()

    def get_queryset(self):
        orders = SellerOrder.objects.filter(seller=self.request.user)
        if "open_only" in self.request.query_params:
            open_only = serializers.BooleanField().run_validation(
                self.request.query_params["open_only"]
            )
            if open_only:
                orders = orders.exclude(
                    status__in=(
                        OrderStatus.DELIVERED,
                        OrderStatus.CANCELLED,
                        OrderStatus.REFUNDED,
                    )
                )
        return orders.select_related(
            "order",
            "warehouse",
            "shipping_quote",
        ).prefetch_related(
            "items",
            "status_history",
            "shipments__provider",
            "shipments__tracking_events",
        )

    @action(detail=True, methods=("post",))
    def pack(self, request, pk=None, **kwargs):
        from apps.shipping.services.shipments import (
            ShipmentError,
            ShipmentOwnershipError,
            pack_seller_order,
        )

        try:
            seller_order, _ = pack_seller_order(
                seller_order=self.get_object(),
                actor=request.user,
            )
        except ShipmentOwnershipError as error:
            raise PermissionDenied(str(error)) from error
        except ShipmentError as error:
            raise ValidationError({"shipment": str(error)}) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(seller_order).data,
            }
        )
