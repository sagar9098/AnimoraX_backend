from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.carts.models import Cart
from apps.carts.services.cart import CartError, validate_variant
from apps.carts.services.pricing import CouponInvalid, calculate_cart_total
from apps.checkout.models import CheckoutQuote
from apps.checkout.services.quote import _json_pricing
from apps.common.db_locks import row_lock_options
from apps.inventory.models import Inventory
from apps.inventory.services.stock import (
    InventoryError,
    consume_reservation,
    reserve_inventory_for_checkout,
)
from apps.promotions.models import CouponUsage
from apps.storefront.currency import get_store_currency

from ..models import (
    Order,
    OrderItem,
    OrderStatus,
    OrderStatusHistory,
    SellerOrder,
)


class OrderCreationError(Exception):
    pass


class CheckoutQuoteConflict(OrderCreationError):
    pass


class OrderIdempotencyConflict(OrderCreationError):
    pass


def _current_pricing_matches(quote, pricing):
    snapshot = quote.pricing_snapshot.get("base_pricing", quote.pricing_snapshot)
    return {
        key: value for key, value in snapshot.items() if key != "shipping_coupon"
    } == _json_pricing(pricing)


def _product_snapshot(product):
    return_policy = product.category.return_policy
    return {
        "id": str(product.id),
        "name": product.name,
        "slug": product.slug,
        "seller_id": str(product.seller_id),
        "category_id": str(product.category_id),
        "brand_id": str(product.brand_id) if product.brand_id else None,
        "base_unit_id": str(product.base_unit_id),
        "return_policy": (
            {
                "id": str(return_policy.id),
                "code": return_policy.code,
                "name": return_policy.name,
                "return_window_days": return_policy.return_window_days,
                "refund_allowed": return_policy.refund_allowed,
                "replacement_allowed": return_policy.replacement_allowed,
            }
            if return_policy
            else None
        ),
    }


def _variant_snapshot(variant):
    return {
        "hs_code": variant.hs_code,
        "country_of_origin": variant.country_of_origin,
        "id": str(variant.id),
        "sku": variant.sku,
        "barcode": variant.barcode,
        "title": variant.title,
        "mrp": str(variant.mrp),
        "selling_price": str(variant.selling_price),
        "requires_shipping": variant.requires_shipping,
        "weight": str(variant.weight) if variant.weight is not None else None,
        "length": str(variant.length) if variant.length is not None else None,
        "width": str(variant.width) if variant.width is not None else None,
        "height": str(variant.height) if variant.height is not None else None,
        "attributes": [
            {
                "code": assignment.attribute.code,
                "value": assignment.attribute_value.value,
                "label": (
                    assignment.attribute_value.label or assignment.attribute_value.value
                ),
            }
            for assignment in variant.attribute_assignments.select_related(
                "attribute",
                "attribute_value",
            )
        ],
    }


def create_order_from_quote(
    *, user, quote_id, idempotency_key, guest_session_id=None, client_context=None
):
    existing = Order.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.user_id != user.id:
            raise OrderIdempotencyConflict(
                "The idempotency key belongs to another customer."
            )
        return existing, False
    try:
        with transaction.atomic():
            from apps.accounts.models import User

            locked_user = User.objects.select_for_update().get(pk=user.pk)
            try:
                quote = (
                    CheckoutQuote.objects.select_for_update(**row_lock_options())
                    .select_related("cart__coupon", "address", "user")
                    .prefetch_related(
                        "seller_quotes__seller",
                        "seller_quotes__warehouse",
                        "seller_quotes__shipping_quote__provider",
                    )
                    .get(pk=quote_id)
                )
            except CheckoutQuote.DoesNotExist as error:
                raise CheckoutQuoteConflict(
                    "The checkout quote does not exist."
                ) from error
            if quote.user_id != user.id:
                raise CheckoutQuoteConflict(
                    "The checkout quote belongs to another customer."
                )
            valid_guest = False
            if guest_session_id and not locked_user.has_usable_password():
                from apps.marketplace.models import GuestCheckoutSession

                valid_guest = (
                    GuestCheckoutSession.objects.select_for_update()
                    .filter(
                        pk=guest_session_id,
                        user=locked_user,
                        cart_id=quote.cart_id,
                        expires_at__gt=timezone.now(),
                    )
                    .exists()
                )
            if locked_user.deleted_at or (
                not locked_user.is_active
                and quote.payment_method not in {"pos_cash", "pos_card", "pos_bank"}
                and not valid_guest
            ):
                raise CheckoutQuoteConflict(
                    "This customer account is no longer active."
                )
            if (
                quote.status != CheckoutQuote.Status.ACTIVE
                or quote.expires_at <= timezone.now()
            ):
                raise CheckoutQuoteConflict(
                    "The checkout quote is expired or already consumed."
                )
            if (
                quote.pricing_snapshot.get("exchange", {}).get(
                    "base_currency", quote.currency
                )
                != get_store_currency()
            ):
                raise CheckoutQuoteConflict(
                    "The store currency changed. Refresh checkout for a new quote."
                )
            if any(
                seller_quote.shipping_quote
                and seller_quote.shipping_quote.expires_at <= timezone.now()
                for seller_quote in quote.seller_quotes.all()
            ):
                raise CheckoutQuoteConflict("A selected shipping quote expired.")
            try:
                cart = Cart.objects.select_for_update().get(
                    pk=quote.cart_id,
                    user=user,
                    status=Cart.Status.POS
                    if quote.payment_method in {"pos_cash", "pos_card", "pos_bank"}
                    else Cart.Status.ACTIVE,
                )
            except Cart.DoesNotExist as error:
                raise CheckoutQuoteConflict(
                    "The quoted cart is no longer active."
                ) from error
            items = list(
                cart.items.filter(saved_for_later=False).select_related(
                    "variant__product__seller",
                    "variant__product__category__tax_category",
                    "variant__product__category__return_policy",
                    "variant__product__base_unit",
                )
            )
            if not items:
                raise CheckoutQuoteConflict("The active cart is empty.")
            try:
                for item in items:
                    validate_variant(item.variant, item.quantity, check_stock=True)
            except CartError as error:
                raise CheckoutQuoteConflict(str(error)) from error
            try:
                pricing = calculate_cart_total(cart, destination=quote.address_snapshot)
            except CouponInvalid as error:
                raise CheckoutQuoteConflict(str(error)) from error
            if not _current_pricing_matches(quote, pricing):
                raise CheckoutQuoteConflict(
                    "Cart price changed; create a new checkout quote."
                )
            from apps.marketplace.policies import (
                business_settings,
                validate_purchase_policy,
            )

            if (
                hasattr(user, "guestcheckoutsession")
                and not business_settings().guest_checkout_enabled
            ):
                raise CheckoutQuoteConflict("Guest checkout is currently disabled.")

            validate_purchase_policy(
                method=quote.payment_method, merchandise_total=pricing["grand_total"]
            )
            pricing_lines = {line["item"].id: line for line in pricing["lines"]}
            order = Order.objects.create(
                booking_source=(client_context or {}).get("source", "unknown"),
                client_details=client_context or {},
                user=user,
                checkout_quote=quote,
                idempotency_key=idempotency_key,
                currency=quote.currency,
                subtotal=quote.subtotal,
                discount_total=quote.discount_total,
                tax_total=quote.tax_total,
                shipping_total=quote.shipping_total,
                grand_total=quote.grand_total,
                payment_method=quote.payment_method,
                address_snapshot=quote.address_snapshot,
                billing_address_snapshot=quote.billing_address_snapshot
                or quote.address_snapshot,
                guest_email=getattr(
                    getattr(user, "guestcheckoutsession", None), "email", ""
                ),
                coupon_snapshot=(
                    {
                        "id": str(cart.coupon_id),
                        "code": cart.coupon.code,
                        "cost_bearer": cart.coupon.cost_bearer,
                        "applies_to": cart.coupon.applies_to,
                        "shipping_discount": quote.pricing_snapshot.get(
                            "shipping_coupon", {}
                        ),
                    }
                    if cart.coupon_id
                    else {}
                ),
                pricing_snapshot=quote.pricing_snapshot,
            )
            seller_orders = {}
            from apps.marketplace.models import Referral

            referral_ids = [
                p["id"]
                for line in quote.pricing_snapshot.get("lines", [])
                for p in line.get("applied_promotions", [])
                if p.get("referral")
            ]
            if referral_ids:
                Referral.objects.filter(
                    pk__in=referral_ids, customer=user, discount_order__isnull=True
                ).update(discount_order=order)
            for index, seller_quote in enumerate(quote.seller_quotes.all(), 1):
                shipping_quote = seller_quote.shipping_quote
                provider_snapshot = {}
                if shipping_quote:
                    provider_snapshot = {
                        "id": str(shipping_quote.provider_id),
                        "code": shipping_quote.provider.code,
                        "name": shipping_quote.provider.name,
                        "rate": str(shipping_quote.rate),
                        "currency": shipping_quote.currency,
                        "estimated_days": shipping_quote.estimated_days,
                        "selection_reason": shipping_quote.selection_reason,
                    }
                seller_orders[seller_quote.seller_id] = SellerOrder.objects.create(
                    seller_order_number=f"{order.order_number}-S{index}",
                    order=order,
                    seller=seller_quote.seller,
                    warehouse=seller_quote.warehouse,
                    shipping_quote=shipping_quote,
                    shipping_provider_snapshot=provider_snapshot,
                    merchandise_subtotal=seller_quote.merchandise_subtotal,
                    discount_total=seller_quote.discount_total,
                    tax_total=seller_quote.tax_total,
                    shipping_total=seller_quote.shipping_total,
                    grand_total=seller_quote.grand_total,
                )
            reservation_expiry = timezone.now() + timedelta(
                minutes=getattr(
                    settings,
                    "ORDER_RESERVATION_EXPIRY_MINUTES",
                    30,
                )
            )
            reservations = []
            for item in items:
                product = item.variant.product
                seller_order = seller_orders[product.seller_id]
                line = pricing_lines[item.id]
                order_item = OrderItem.objects.create(
                    seller_order=seller_order,
                    product=product,
                    variant=item.variant,
                    product_snapshot=_product_snapshot(product),
                    variant_snapshot=_variant_snapshot(item.variant),
                    quantity=item.quantity,
                    unit_price=line["unit_price"],
                    subtotal=line["subtotal"],
                    promotion_discount=line["promotion_discount"],
                    coupon_discount=line["coupon_discount"],
                    tax_rate=line["tax_rate"],
                    tax_components=line.get("tax_components", []),
                    tax_amount=line["tax"],
                    total=line["total"],
                )
                try:
                    inventory = Inventory.objects.select_related(
                        "warehouse",
                        "variant__product",
                    ).get(
                        warehouse=seller_order.warehouse,
                        variant=item.variant,
                    )
                except Inventory.DoesNotExist as error:
                    raise CheckoutQuoteConflict(
                        f"Selected warehouse no longer stocks {item.variant.sku}."
                    ) from error
                try:
                    reservation = reserve_inventory_for_checkout(
                        inventory=inventory,
                        quantity=item.quantity,
                        customer=user,
                        idempotency_key=(f"order-{order.id}-{item.variant_id}"),
                        reference_id=str(order_item.id),
                        expires_at=reservation_expiry,
                    )
                except InventoryError as error:
                    raise CheckoutQuoteConflict(str(error)) from error
                order_item.inventory_reservation = reservation
                order_item.save(update_fields=("inventory_reservation",))
                reservations.append((reservation, seller_order.seller))
            import logging
            transaction.on_commit(lambda: logging.getLogger("security.orders").info(
                "Order booked order=%s user=%s source=%s device=%s os=%s",
                order.pk, user.pk, order.booking_source,
                order.client_details.get("device", "Unknown"),
                order.client_details.get("os", "Unknown"),
            ))
            OrderStatusHistory.objects.create(
                order=order,
                status=order.status,
                actor=user,
                note=f"Order created from checkout quote. Source: {order.booking_source}; device: {order.client_details.get('device', 'Unknown')}; OS: {order.client_details.get('os', 'Unknown')}",
            )
            for seller_order in seller_orders.values():
                OrderStatusHistory.objects.create(
                    order=order,
                    seller_order=seller_order,
                    status=seller_order.status,
                    actor=user,
                    note="Seller order created.",
                )
            if order.payment_method == "wallet":
                from apps.marketplace.wallets import pay_order_from_wallet

                pay_order_from_wallet(order)
            if order.payment_method in {
                "cod",
                "wallet",
                "pos_cash",
                "pos_card",
                "pos_bank",
            }:
                for reservation, seller in reservations:
                    consume_reservation(reservation=reservation, actor=seller)
                order.status = OrderStatus.CONFIRMED
                order.save(update_fields=("status", "updated_at"))
                OrderStatusHistory.objects.create(
                    order=order,
                    status=order.status,
                    actor=user,
                    note="Cash-on-delivery order confirmed and stock consumed.",
                )
                for seller_order in seller_orders.values():
                    seller_order.status = OrderStatus.CONFIRMED
                    seller_order.save(update_fields=("status", "updated_at"))
                    OrderStatusHistory.objects.create(
                        order=order,
                        seller_order=seller_order,
                        status=seller_order.status,
                        actor=user,
                        note="Cash-on-delivery seller order confirmed.",
                    )
            if cart.coupon_id:
                CouponUsage.objects.create(
                    coupon=cart.coupon,
                    user=user,
                    order_reference=order.order_number,
                    discount_amount=Decimal(quote.pricing_snapshot["coupon_discount"])
                    + Decimal(
                        quote.pricing_snapshot.get("shipping_coupon", {}).get(
                            "total", "0"
                        )
                    ),
                )
            quote.status = CheckoutQuote.Status.CONSUMED
            quote.consumed_at = timezone.now()
            quote.save(update_fields=("status", "consumed_at"))
            cart.status = Cart.Status.CONVERTED
            cart.save(update_fields=("status", "updated_at"))
            return order, True
    except IntegrityError:
        existing = Order.objects.filter(idempotency_key=idempotency_key).first()
        if existing and existing.user_id == user.id:
            return existing, False
        raise
