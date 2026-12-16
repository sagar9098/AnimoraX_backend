import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.checkout.models import CheckoutQuote
from apps.inventory.models import InventoryReservation, Warehouse
from apps.products.models import Product, ProductVariant
from apps.shipping.models import ShippingQuote


def generate_order_number():
    return f"AX-{uuid.uuid4().hex[:20].upper()}"


class OrderStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PAYMENT_PENDING = "payment_pending", "Payment pending"
    PAYMENT_FAILED = "payment_failed", "Payment failed"
    CONFIRMED = "confirmed", "Confirmed"
    REVISION_PENDING = "revision_pending", "Revision awaiting payment reconciliation"
    PROCESSING = "processing", "Processing"
    PACKED = "packed", "Packed"
    READY_FOR_PICKUP = "ready_for_pickup", "Ready for pickup"
    SHIPPED = "shipped", "Shipped"
    IN_TRANSIT = "in_transit", "In transit"
    OUT_FOR_DELIVERY = "out_for_delivery", "Out for delivery"
    DELIVERED = "delivered", "Delivered"
    DELIVERY_FAILED = "delivery_failed", "Delivery failed"
    CANCELLED = "cancelled", "Cancelled"
    RETURN_REQUESTED = "return_requested", "Return requested"
    RETURN_APPROVED = "return_approved", "Return approved"
    PICKED_UP = "picked_up", "Picked up"
    REFUNDED = "refunded", "Refunded"
    PARTIALLY_REFUNDED = "partially_refunded", "Partially refunded"


ORDER_STATUS_CHOICES = OrderStatus.choices


class Order(models.Model):
    booking_source = models.CharField(max_length=16, default="unknown", editable=False)
    client_details = models.JSONField(default=dict, editable=False)
    stock_expired_at = models.DateTimeField(null=True, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order_number = models.CharField(
        max_length=32,
        unique=True,
        default=generate_order_number,
        editable=False,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="orders",
    )
    checkout_quote = models.OneToOneField(
        CheckoutQuote,
        on_delete=models.PROTECT,
        related_name="order",
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=24,
        choices=OrderStatus.choices,
        default=OrderStatus.PAYMENT_PENDING,
    )
    currency = models.CharField(max_length=3)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    discount_total = models.DecimalField(max_digits=14, decimal_places=2)
    tax_total = models.DecimalField(max_digits=14, decimal_places=2)
    shipping_total = models.DecimalField(max_digits=14, decimal_places=2)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2)
    payment_method = models.CharField(max_length=32)
    address_snapshot = models.JSONField()
    billing_address_snapshot = models.JSONField(default=dict, blank=True)
    guest_email = models.EmailField(blank=True)
    coupon_snapshot = models.JSONField(default=dict, blank=True)
    pricing_snapshot = models.JSONField()
    placed_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-placed_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(subtotal__gte=0)
                & Q(discount_total__gte=0)
                & Q(tax_total__gte=0)
                & Q(shipping_total__gte=0)
                & Q(grand_total__gte=0),
                name="order_totals_nonnegative",
            )
        ]
        indexes = [
            models.Index(
                fields=("user", "status", "placed_at"),
                name="order_user_status_time_idx",
            )
        ]

    def __str__(self):
        return self.order_number


class SellerOrder(models.Model):
    address_snapshot = models.JSONField(default=dict, blank=True)
    billing_address_snapshot = models.JSONField(default=dict, blank=True)

    @property
    def delivery_address(self):
        return self.address_snapshot or self.order.address_snapshot

    @property
    def invoice_address(self):
        return (
            self.billing_address_snapshot
            or self.order.billing_address_snapshot
            or self.delivery_address
        )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller_order_number = models.CharField(
        max_length=40,
        unique=True,
        default=generate_order_number,
        editable=False,
    )
    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name="seller_orders",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="seller_orders",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="seller_orders",
    )
    shipping_quote = models.ForeignKey(
        ShippingQuote,
        on_delete=models.PROTECT,
        related_name="seller_orders",
        null=True,
        blank=True,
    )
    shipping_provider_snapshot = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=24,
        choices=OrderStatus.choices,
        default=OrderStatus.PAYMENT_PENDING,
    )
    merchandise_subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    discount_total = models.DecimalField(max_digits=14, decimal_places=2)
    tax_total = models.DecimalField(max_digits=14, decimal_places=2)
    shipping_total = models.DecimalField(max_digits=14, decimal_places=2)
    grand_total = models.DecimalField(max_digits=14, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("order", "seller"),
                name="order_seller_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("seller", "status", "created_at"),
                name="seller_order_status_idx",
            )
        ]

    def __str__(self):
        return self.seller_order_number


class ActiveOrderItemManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(is_removed=False)


class OrderItem(models.Model):
    is_removed = models.BooleanField(default=False)
    objects = ActiveOrderItemManager()
    all_objects = models.Manager()

    tax_components = models.JSONField(default=list, blank=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller_order = models.ForeignKey(
        SellerOrder,
        on_delete=models.PROTECT,
        related_name="items",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.SET_NULL,
        related_name="order_items",
        null=True,
        blank=True,
    )
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.SET_NULL,
        related_name="order_items",
        null=True,
        blank=True,
    )
    inventory_reservation = models.OneToOneField(
        InventoryReservation,
        on_delete=models.PROTECT,
        related_name="order_item",
        null=True,
        blank=True,
    )
    product_snapshot = models.JSONField()
    variant_snapshot = models.JSONField()
    quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        validators=(MinValueValidator(Decimal("0.001")),),
    )
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    promotion_discount = models.DecimalField(max_digits=14, decimal_places=2)
    coupon_discount = models.DecimalField(max_digits=14, decimal_places=2)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="order_item_quantity_positive",
            )
        ]

    def __str__(self):
        return str(self.variant_snapshot.get("sku", self.id))


class OrderStatusHistory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        Order,
        on_delete=models.PROTECT,
        related_name="status_history",
    )
    seller_order = models.ForeignKey(
        SellerOrder,
        on_delete=models.PROTECT,
        related_name="status_history",
        null=True,
        blank=True,
    )
    status = models.CharField(max_length=24, choices=OrderStatus.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="order_status_events",
        null=True,
        blank=True,
    )
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(
                fields=("order", "created_at"),
                name="order_history_order_idx",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Order status history is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Order status history is immutable.")

    def __str__(self):
        return f"{self.order.order_number} - {self.status}"
