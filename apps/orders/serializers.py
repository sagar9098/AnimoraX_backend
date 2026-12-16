from django.core.exceptions import ObjectDoesNotExist

from apps.common import api_serializers as serializers
from apps.shipping.serializers import ShipmentSerializer

from .models import Order, OrderItem, OrderStatusHistory, SellerOrder
from .services.cancellation import cancellation_blocker


class OrderStatusHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderStatusHistory
        fields = (
            "id",
            "seller_order",
            "status",
            "actor",
            "note",
            "created_at",
        )


class OrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = (
            "id",
            "product_snapshot",
            "variant_snapshot",
            "quantity",
            "unit_price",
            "subtotal",
            "promotion_discount",
            "coupon_discount",
            "tax_rate",
            "tax_amount",
            "total",
            "created_at",
        )


class SellerOrderSerializer(serializers.ModelSerializer):
    booking_source = serializers.CharField(
        source="order.booking_source", read_only=True
    )
    address_snapshot = serializers.JSONField(source="delivery_address", read_only=True)
    billing_address_snapshot = serializers.JSONField(
        source="invoice_address", read_only=True
    )

    currency = serializers.CharField(source="order.currency", read_only=True)
    items = OrderItemSerializer(many=True, read_only=True)
    status_history = OrderStatusHistorySerializer(many=True, read_only=True)
    shipments = ShipmentSerializer(many=True, read_only=True)

    class Meta:
        model = SellerOrder
        fields = (
            "id",
            "seller_order_number",
            "booking_source",
            "address_snapshot",
            "billing_address_snapshot",
            "currency",
            "seller",
            "warehouse",
            "shipping_provider_snapshot",
            "status",
            "merchandise_subtotal",
            "discount_total",
            "tax_total",
            "shipping_total",
            "grand_total",
            "items",
            "status_history",
            "shipments",
            "created_at",
            "updated_at",
        )


class OrderSerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        result = super().to_representation(instance)
        request = self.context.get("request")
        if request and (
            request.user.is_superuser
            or request.user.is_staff
            or request.user.groups.filter(name="admin").exists()
        ):
            result["client_details"] = instance.client_details
        return result

    seller_orders = SellerOrderSerializer(many=True, read_only=True)
    status_history = OrderStatusHistorySerializer(many=True, read_only=True)
    can_cancel = serializers.SerializerMethodField()
    cancellation_blocker = serializers.SerializerMethodField()
    payment_id = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = (
            "id",
            "order_number",
            "booking_source",
            "checkout_quote",
            "status",
            "currency",
            "subtotal",
            "discount_total",
            "tax_total",
            "shipping_total",
            "grand_total",
            "payment_method",
            "payment_id",
            "address_snapshot",
            "billing_address_snapshot",
            "coupon_snapshot",
            "pricing_snapshot",
            "seller_orders",
            "status_history",
            "placed_at",
            "updated_at",
            "can_cancel",
            "cancellation_blocker",
        )

    def get_can_cancel(self, order):
        return not cancellation_blocker(order)

    def get_cancellation_blocker(self, order):
        return cancellation_blocker(order)

    def get_payment_id(self, order):
        try:
            return order.payment.id
        except ObjectDoesNotExist:
            return None


class OrderCancellationSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class OrderCreateSerializer(serializers.Serializer):
    checkout_quote = serializers.UUIDField()
    idempotency_key = serializers.CharField(max_length=128)
