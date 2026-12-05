"""Audited replacement of orders that have not entered fulfilment or payment."""

from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsAdmin
from apps.carts.models import Cart
from apps.carts.services.cart import CartError, add_cart_item
from apps.checkout.models import Address
from apps.checkout.services.quote import CheckoutError, create_checkout_quote
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.orders.models import Order, OrderItem
from apps.orders.services.cancellation import (
    OrderCancellationError,
    cancel_customer_order,
    cancellation_blocker,
)
from apps.orders.services.creation import OrderCreationError, create_order_from_quote

from .api import EnvelopeMixin
from .models import OrderRevision


class RevisionLineSerializer(serializers.Serializer):
    order_item = serializers.UUIDField()
    quantity = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001")
    )


class RevisionSerializer(serializers.Serializer):
    items = RevisionLineSerializer(many=True, allow_empty=False)
    reason = serializers.CharField(min_length=3, max_length=500)
    idempotency_key = serializers.CharField(max_length=100)

    def validate_items(self, value):
        ids = [row["order_item"] for row in value]
        if len(ids) > 100 or len(ids) != len(set(ids)):
            raise ValidationError("Supply up to 100 distinct order items.")
        return value


@transaction.atomic
def revise_order(
    *,
    order_id,
    actor,
    items,
    reason,
    idempotency_key,
    reconciled=False,
    replacement_payment_method=None,
):
    from apps.accounts.models import User

    order = get_object_or_404(
        Order.objects.select_for_update(**row_lock_options()).select_related("user"),
        pk=order_id,
    )
    User.objects.select_for_update().get(pk=order.user_id)
    existing = OrderRevision.objects.filter(idempotency_key=idempotency_key).first()
    fingerprint = sorted(
        (str(row["order_item"]), str(row["quantity"])) for row in items
    )
    if existing:
        if (
            existing.original_order_id != order.pk
            or existing.actor_id != actor.pk
            or existing.request_items != [list(row) for row in fingerprint]
            or existing.reason != reason
        ):
            raise ValidationError(
                "This revision key was already used for another request."
            )
        return existing
    if OrderRevision.objects.filter(original_order=order).exists():
        raise ValidationError(
            "This order already has a replacement. Edit the replacement instead."
        )
    blocker = cancellation_blocker(order, allow_refunded=reconciled)
    if blocker:
        raise ValidationError(blocker)
    if order.payment_method not in {"cod", "online", "offline"}:
        raise ValidationError("This payment method requires assisted changes.")
    lines = {
        item.pk: item
        for item in OrderItem.objects.filter(seller_order__order=order).select_related(
            "variant__product"
        )
    }
    if any(row["order_item"] not in lines for row in items):
        raise ValidationError("Every item must belong to this order.")
    before = {
        "order_number": order.order_number,
        "grand_total": str(order.grand_total),
        "currency": order.currency,
        "items": [
            {
                "id": str(item.pk),
                "product": item.product_snapshot,
                "variant": item.variant_snapshot,
                "quantity": str(item.quantity),
                "total": str(item.total),
            }
            for item in lines.values()
        ],
    }
    address_fields = {field.name for field in Address._meta.fields} - {
        "id",
        "user",
        "is_default",
        "created_at",
        "updated_at",
        "label",
    }
    address = Address.objects.create(
        user=order.user,
        label="Order revision delivery",
        **{
            key: value
            for key, value in order.address_snapshot.items()
            if key in address_fields
        },
    )
    active = Cart.objects.filter(user=order.user, status="active").first()
    if active:
        Cart.objects.filter(pk=active.pk).update(status="abandoned")
    cart = Cart.objects.create(
        user=order.user,
        coupon=None if reconciled else order.checkout_quote.cart.coupon,
        currency=order.currency,
    )
    # Existing cancellation restores stock with immutable inventory transactions.
    cancel_customer_order(
        user=order.user,
        order_id=order.pk,
        reason=f"Order revision: {reason}",
        allow_refunded=reconciled,
    )
    for row in items:
        variant = lines[row["order_item"]].variant
        if not variant:
            raise ValidationError("An archived item cannot be reordered.")
        add_cart_item(cart=cart, variant=variant, quantity=row["quantity"])
    quote = create_checkout_quote(
        user=order.user,
        cart=cart,
        address=address,
        payment_method=replacement_payment_method or order.payment_method,
        currency=order.currency,
    )
    quote.address_snapshot = order.address_snapshot
    quote.billing_address_snapshot = order.billing_address_snapshot
    quote.save(update_fields=("address_snapshot", "billing_address_snapshot"))
    replacement, _ = create_order_from_quote(
        user=order.user,
        quote_id=quote.pk,
        idempotency_key=f"revision-{idempotency_key}",
    )
    revision = OrderRevision.objects.create(
        original_order=order,
        replacement_order=replacement,
        actor=actor,
        reason=reason,
        request_items=[list(row) for row in fingerprint],
        snapshot=before,
        amount_difference=replacement.grand_total - order.grand_total,
        idempotency_key=idempotency_key,
    )
    if active:
        Cart.objects.filter(pk=active.pk).update(status="active")
    return revision


class OrderRevisionView(EnvelopeMixin, APIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = RevisionSerializer

    def authorized_order(self, request, order_id):
        order = get_object_or_404(Order, pk=order_id)
        if order.user_id != request.user.pk and not IsAdmin().has_permission(
            request, self
        ):
            raise PermissionDenied(
                "Only the buyer or an administrator may revise this order."
            )
        return order

    def get(self, request, order_id):
        order = self.authorized_order(request, order_id)
        return Response(
            list(
                OrderRevision.objects.filter(original_order=order).values(
                    "id",
                    "replacement_order_id",
                    "reason",
                    "amount_difference",
                    "snapshot",
                    "created_at",
                )
            )
        )

    def post(self, request, order_id):
        self.authorized_order(request, order_id)
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            revision = revise_order(
                order_id=order_id, actor=request.user, **serializer.validated_data
            )
        except (
            CartError,
            CheckoutError,
            OrderCreationError,
            OrderCancellationError,
        ) as error:
            raise ValidationError(str(error)) from error
        return Response(
            {
                "id": revision.pk,
                "replacement_order": revision.replacement_order_id,
                "amount_difference": revision.amount_difference,
            },
            status=201,
        )
