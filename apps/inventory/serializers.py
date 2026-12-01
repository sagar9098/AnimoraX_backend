from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError

from apps.common import api_serializers as serializers
from apps.products.models import ProductVariant

from .models import (
    Inventory,
    InventoryReservation,
    InventoryTransaction,
    Warehouse,
)


class WarehouseSerializer(serializers.ModelSerializer):
    seller_email = serializers.EmailField(source="seller.email", read_only=True)

    class Meta:
        model = Warehouse
        fields = (
            "id",
            "seller",
            "seller_email",
            "name",
            "code",
            "address_line_1",
            "address_line_2",
            "city",
            "state",
            "postal_code",
            "country_code",
            "is_default",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "seller", "created_at", "updated_at")

    def validate(self, attributes):
        candidate = (
            Warehouse(seller=self.context["request"].user)
            if self.instance is None
            else self.instance
        )
        for field_name, value in attributes.items():
            setattr(candidate, field_name, value)
        try:
            candidate.full_clean(validate_constraints=False)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error
        return attributes


class InventorySerializer(serializers.ModelSerializer):
    warehouse_code = serializers.CharField(source="warehouse.code", read_only=True)
    variant_sku = serializers.CharField(source="variant.sku", read_only=True)
    product_name = serializers.CharField(
        source="variant.product.name",
        read_only=True,
    )
    available_quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=3,
        read_only=True,
    )
    is_low_stock = serializers.BooleanField(read_only=True)

    class Meta:
        model = Inventory
        fields = (
            "id",
            "warehouse",
            "warehouse_code",
            "variant",
            "variant_sku",
            "product_name",
            "on_hand_quantity",
            "reserved_quantity",
            "available_quantity",
            "damaged_quantity",
            "returned_quantity",
            "in_transit_quantity",
            "low_stock_threshold",
            "is_low_stock",
            "allow_backorder",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class InventoryAdjustmentSerializer(serializers.Serializer):
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all())
    variant = serializers.PrimaryKeyRelatedField(
        queryset=ProductVariant.objects.select_related("product")
    )
    on_hand_delta = serializers.DecimalField(
        max_digits=15,
        decimal_places=3,
        required=False,
        default=0,
    )
    damaged_delta = serializers.DecimalField(
        max_digits=15,
        decimal_places=3,
        required=False,
        default=0,
    )
    returned_delta = serializers.DecimalField(
        max_digits=15,
        decimal_places=3,
        required=False,
        default=0,
    )
    in_transit_delta = serializers.DecimalField(
        max_digits=15,
        decimal_places=3,
        required=False,
        default=0,
    )
    low_stock_threshold = serializers.DecimalField(
        max_digits=15,
        decimal_places=3,
        min_value=0,
        required=False,
    )
    allow_backorder = serializers.BooleanField(required=False)
    reference = serializers.CharField(max_length=255, required=False, default="")
    note = serializers.CharField(required=False, default="", allow_blank=True)
    idempotency_key = serializers.CharField(
        max_length=128,
        required=False,
        allow_blank=False,
    )


class ReservationRequestSerializer(serializers.Serializer):
    quantity = serializers.DecimalField(
        max_digits=15,
        decimal_places=3,
        min_value=Decimal("0.001"),
    )
    idempotency_key = serializers.CharField(max_length=128)
    reference_type = serializers.CharField(
        max_length=64,
        required=False,
        default="",
        allow_blank=True,
    )
    reference_id = serializers.CharField(
        max_length=128,
        required=False,
        default="",
        allow_blank=True,
    )
    expires_at = serializers.DateTimeField(required=False, allow_null=True)


class InventoryReservationSerializer(serializers.ModelSerializer):
    warehouse_code = serializers.CharField(
        source="inventory.warehouse.code",
        read_only=True,
    )
    variant_sku = serializers.CharField(
        source="inventory.variant.sku",
        read_only=True,
    )

    class Meta:
        model = InventoryReservation
        fields = (
            "id",
            "inventory",
            "warehouse_code",
            "variant_sku",
            "quantity",
            "status",
            "reference_type",
            "reference_id",
            "idempotency_key",
            "expires_at",
            "released_at",
            "consumed_at",
            "created_at",
        )
        read_only_fields = fields


class InventoryTransactionSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(
        source="actor.email",
        read_only=True,
        allow_null=True,
    )
    warehouse_code = serializers.CharField(
        source="inventory.warehouse.code",
        read_only=True,
    )
    variant_sku = serializers.CharField(
        source="inventory.variant.sku",
        read_only=True,
    )

    class Meta:
        model = InventoryTransaction
        fields = (
            "id",
            "inventory",
            "warehouse_code",
            "variant_sku",
            "reservation",
            "actor",
            "actor_email",
            "transaction_type",
            "on_hand_delta",
            "reserved_delta",
            "damaged_delta",
            "returned_delta",
            "in_transit_delta",
            "on_hand_after",
            "reserved_after",
            "damaged_after",
            "returned_after",
            "in_transit_after",
            "reference",
            "note",
            "idempotency_key",
            "created_at",
        )
        read_only_fields = fields
