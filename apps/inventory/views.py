import uuid

from django.db import IntegrityError, transaction
from django.db.models import DecimalField, ExpressionWrapper, F
from django.db.models.deletion import ProtectedError
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import IsSeller
from apps.catalogue.pagination import CataloguePageNumberPagination

from .models import (
    Inventory,
    InventoryReservation,
    InventoryTransaction,
    Warehouse,
)
from .serializers import (
    InventoryAdjustmentSerializer,
    InventoryReservationSerializer,
    InventorySerializer,
    InventoryTransactionSerializer,
    ReservationRequestSerializer,
    WarehouseSerializer,
)
from .services.stock import (
    InsufficientStock,
    InvalidInventoryOperation,
    InventoryConflict,
    InventoryOwnershipError,
    adjust_inventory,
    consume_reservation,
    release_reservation,
    reserve_inventory,
)


def _uuid_query_param(request, name):
    """Return a validated UUID query parameter, or None when absent."""
    value = request.query_params.get(name)
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as error:
        raise ValidationError({name: "Must be a valid UUID."}) from error


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(queryset, many=True).data,
            }
        )

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(self.get_object()).data,
            }
        )


def _service_error(error):
    if isinstance(error, InventoryOwnershipError):
        raise PermissionDenied(str(error)) from error
    if isinstance(
        error,
        (InventoryConflict, InsufficientStock, InvalidInventoryOperation),
    ):
        raise ValidationError({"inventory": str(error)}) from error
    raise error


class WarehouseViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = WarehouseSerializer
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = ("name", "code", "city", "state", "postal_code")
    ordering_fields = ("name", "created_at", "updated_at")
    queryset = Warehouse.objects.all()

    def get_queryset(self):
        return Warehouse.objects.filter(seller=self.request.user)

    def _save(self, serializer):
        with transaction.atomic():
            warehouses = Warehouse.objects.select_for_update().filter(
                seller=self.request.user
            )
            requested_default = serializer.validated_data.get(
                "is_default",
                serializer.instance.is_default if serializer.instance else False,
            )
            if serializer.instance is None and not warehouses.exists():
                requested_default = True
            if requested_default:
                warehouses.exclude(
                    pk=serializer.instance.pk if serializer.instance else None
                ).update(is_default=False)
            return serializer.save(
                seller=self.request.user,
                is_default=requested_default,
            )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            warehouse = self._save(serializer)
        except IntegrityError as error:
            raise ValidationError(
                {"warehouse": "A warehouse with this code already exists."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(warehouse).data,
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
        try:
            warehouse = self._save(serializer)
        except IntegrityError as error:
            raise ValidationError(
                {"warehouse": "A warehouse with this code already exists."}
            ) from error
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(warehouse).data,
            }
        )

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError as error:
            raise ValidationError(
                {
                    "warehouse": (
                        "A warehouse with inventory history cannot be deleted; "
                        "mark it inactive instead."
                    )
                }
            ) from error


class InventoryViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = InventorySerializer
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = (
        "warehouse__name",
        "warehouse__code",
        "variant__sku",
        "variant__product__name",
    )
    ordering_fields = (
        "created_at",
        "updated_at",
        "on_hand_quantity",
        "reserved_quantity",
        "low_stock_threshold",
    )
    queryset = Inventory.objects.all()

    def get_queryset(self):
        queryset = Inventory.objects.filter(
            warehouse__seller=self.request.user
        ).select_related("warehouse", "variant__product")
        warehouse_id = _uuid_query_param(self.request, "warehouse")
        variant_id = _uuid_query_param(self.request, "variant")
        if warehouse_id:
            queryset = queryset.filter(warehouse_id=warehouse_id)
        if variant_id:
            queryset = queryset.filter(variant_id=variant_id)
        if self.request.query_params.get("low_stock", "").lower() in {
            "1",
            "true",
            "yes",
        }:
            available = ExpressionWrapper(
                F("on_hand_quantity") - F("reserved_quantity"),
                output_field=DecimalField(max_digits=15, decimal_places=3),
            )
            queryset = queryset.annotate(calculated_available=available).filter(
                calculated_available__lte=F("low_stock_threshold")
            )
        return queryset

    def get_serializer_class(self):
        if self.action == "adjust":
            return InventoryAdjustmentSerializer
        if self.action == "reserve":
            return ReservationRequestSerializer
        return InventorySerializer

    @action(detail=False, methods=("post",))
    def adjust(self, request, **kwargs):
        request_serializer = self.get_serializer(data=request.data)
        request_serializer.is_valid(raise_exception=True)
        data = dict(request_serializer.validated_data)
        warehouse = data.pop("warehouse")
        variant = data.pop("variant")
        deltas = {
            "on_hand_quantity": data.pop("on_hand_delta"),
            "damaged_quantity": data.pop("damaged_delta"),
            "returned_quantity": data.pop("returned_delta"),
            "in_transit_quantity": data.pop("in_transit_delta"),
        }
        try:
            inventory, event = adjust_inventory(
                warehouse=warehouse,
                variant=variant,
                actor=request.user,
                deltas=deltas,
                **data,
            )
        except (
            InventoryOwnershipError,
            InventoryConflict,
            InsufficientStock,
            InvalidInventoryOperation,
        ) as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "inventory": InventorySerializer(inventory).data,
                    "transaction": InventoryTransactionSerializer(event).data,
                },
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=("post",))
    def reserve(self, request, pk=None, **kwargs):
        inventory = self.get_object()
        request_serializer = self.get_serializer(data=request.data)
        request_serializer.is_valid(raise_exception=True)
        try:
            reservation = reserve_inventory(
                inventory=inventory,
                actor=request.user,
                **request_serializer.validated_data,
            )
        except (
            InventoryOwnershipError,
            InventoryConflict,
            InsufficientStock,
            InvalidInventoryOperation,
        ) as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": InventoryReservationSerializer(reservation).data,
            },
            status=status.HTTP_201_CREATED,
        )


class InventoryReservationViewSet(
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsSeller,)
    serializer_class = InventoryReservationSerializer
    filter_backends = (OrderingFilter,)
    ordering_fields = ("created_at", "expires_at", "quantity", "status")
    queryset = InventoryReservation.objects.all()

    def get_queryset(self):
        queryset = InventoryReservation.objects.filter(
            inventory__warehouse__seller=self.request.user
        ).select_related(
            "inventory__warehouse",
            "inventory__variant__product",
        )
        requested_status = self.request.query_params.get("status")
        if requested_status:
            queryset = queryset.filter(status=requested_status)
        return queryset

    def _change_status(self, request, operation):
        try:
            reservation = operation(
                reservation=self.get_object(),
                actor=request.user,
            )
        except (
            InventoryOwnershipError,
            InventoryConflict,
            InsufficientStock,
            InvalidInventoryOperation,
        ) as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(reservation).data,
            }
        )

    @action(detail=True, methods=("post",))
    def release(self, request, pk=None, **kwargs):
        return self._change_status(request, release_reservation)

    @action(detail=True, methods=("post",))
    def consume(self, request, pk=None, **kwargs):
        return self._change_status(request, consume_reservation)


class InventoryTransactionViewSet(
    SuccessEnvelopeMixin,
    ReadOnlyModelViewSet,
):
    permission_classes = (IsSeller,)
    serializer_class = InventoryTransactionSerializer
    filter_backends = (SearchFilter, OrderingFilter)
    search_fields = (
        "inventory__warehouse__code",
        "inventory__variant__sku",
        "reference",
        "note",
    )
    ordering_fields = ("created_at", "transaction_type")
    queryset = InventoryTransaction.objects.all()

    def get_queryset(self):
        queryset = InventoryTransaction.objects.filter(
            inventory__warehouse__seller=self.request.user
        ).select_related(
            "inventory__warehouse",
            "inventory__variant__product",
            "reservation",
            "actor",
        )
        inventory_id = _uuid_query_param(self.request, "inventory")
        transaction_type = self.request.query_params.get("transaction_type")
        if inventory_id:
            queryset = queryset.filter(inventory_id=inventory_id)
        if transaction_type:
            queryset = queryset.filter(transaction_type=transaction_type)
        return queryset
