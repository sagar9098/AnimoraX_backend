import hashlib
import secrets
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce

from apps.common.db_locks import row_lock_options
from apps.inventory.models import Inventory
from apps.products.models import Product
from apps.storefront.currency import get_store_currency

from ..models import Cart, CartItem

QUANTITY_STEP = Decimal("0.001")


class CartError(Exception):
    pass


class CartNotFound(CartError):
    pass


class InvalidCartQuantity(CartError):
    pass


class CartStockUnavailable(CartError):
    pass


class InvalidCartProduct(CartError):
    pass


def hash_guest_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_guest_cart():
    token = secrets.token_urlsafe(36)
    cart = Cart.objects.create(
        guest_token_hash=hash_guest_token(token), currency=get_store_currency()
    )
    return cart, token


def get_or_create_customer_cart(user):
    try:
        return Cart.objects.get(user=user, status=Cart.Status.ACTIVE)
    except Cart.DoesNotExist:
        try:
            return Cart.objects.create(user=user, currency=get_store_currency())
        except IntegrityError:
            return Cart.objects.get(user=user, status=Cart.Status.ACTIVE)


def resolve_cart(*, user=None, guest_token=None, for_update=False):
    queryset = Cart.objects
    if for_update:
        queryset = queryset.select_for_update()
    if user and user.is_authenticated:
        return get_or_create_customer_cart(user)
    if not guest_token:
        raise CartNotFound("A guest cart token is required.")
    try:
        return queryset.get(
            guest_token_hash=hash_guest_token(guest_token),
            status=Cart.Status.ACTIVE,
        )
    except Cart.DoesNotExist as error:
        raise CartNotFound("The guest cart token is invalid or inactive.") from error


def normalize_quantity(variant, value):
    try:
        quantity = Decimal(value).quantize(QUANTITY_STEP)
    except (InvalidOperation, TypeError, ValueError) as error:
        raise InvalidCartQuantity("Quantity must be a valid decimal.") from error
    product = variant.product
    if quantity < product.minimum_quantity:
        raise InvalidCartQuantity(f"Minimum quantity is {product.minimum_quantity}.")
    if product.maximum_quantity is not None and quantity > product.maximum_quantity:
        raise InvalidCartQuantity(f"Maximum quantity is {product.maximum_quantity}.")
    if (quantity - product.minimum_quantity) % product.quantity_step != 0:
        raise InvalidCartQuantity(
            f"Quantity must follow a step of {product.quantity_step}."
        )
    precision = product.base_unit.decimal_precision
    if not product.base_unit.allows_decimal:
        precision = 0
    effective_places = max(0, -quantity.normalize().as_tuple().exponent)
    if effective_places > precision:
        raise InvalidCartQuantity(
            f"This product supports at most {precision} decimal places."
        )
    return quantity


def validate_live_stock(variant, quantity):
    balances = Inventory.objects.filter(
        variant=variant,
        warehouse__is_active=True,
    )
    if balances.filter(allow_backorder=True).exists():
        return
    available = balances.aggregate(
        total=Coalesce(
            Sum("on_hand_quantity") - Sum("reserved_quantity"),
            Decimal("0.000"),
        )
    )["total"]
    if available < quantity:
        raise CartStockUnavailable(
            f"Only {available} is currently available for this variant."
        )


def validate_variant(variant, quantity, *, check_stock=True):
    from apps.marketplace.policies import store_can_sell

    if not store_can_sell(variant.product.seller_id):
        raise InvalidCartProduct("This store is currently closed or unavailable.")
    if not variant.is_active or variant.product.status != Product.Status.APPROVED:
        raise InvalidCartProduct(
            "Only active variants of approved products can be used."
        )
    normalized = normalize_quantity(variant, quantity)
    if check_stock:
        validate_live_stock(variant, normalized)
    return normalized


def add_cart_item(*, cart, variant, quantity, saved_for_later=False, for_pos=False):
    with transaction.atomic():
        locked_cart = Cart.objects.select_for_update().get(
            pk=cart.pk,
            status=Cart.Status.POS if for_pos else Cart.Status.ACTIVE,
        )
        existing = (
            CartItem.objects.select_for_update()
            .filter(cart=locked_cart, variant=variant)
            .first()
        )
        requested = Decimal(quantity)
        resulting = requested + existing.quantity if existing else requested
        normalized = validate_variant(
            variant,
            resulting,
            check_stock=not saved_for_later,
        )
        if existing:
            existing.quantity = normalized
            existing.saved_for_later = saved_for_later
            existing.save(update_fields=("quantity", "saved_for_later", "updated_at"))
            item = existing
        else:
            item = CartItem.objects.create(
                cart=locked_cart,
                variant=variant,
                quantity=normalized,
                saved_for_later=saved_for_later,
            )
        locked_cart.save(update_fields=("updated_at",))
        return item


def update_cart_item(*, item, quantity=None, saved_for_later=None):
    with transaction.atomic():
        locked = (
            CartItem.objects.select_for_update(**row_lock_options())
            .select_related("cart", "variant__product__base_unit")
            .get(pk=item.pk, cart__status=Cart.Status.ACTIVE)
        )
        target_saved = (
            locked.saved_for_later if saved_for_later is None else saved_for_later
        )
        target_quantity = locked.quantity if quantity is None else quantity
        locked.quantity = validate_variant(
            locked.variant,
            target_quantity,
            check_stock=not target_saved,
        )
        locked.saved_for_later = target_saved
        locked.save(update_fields=("quantity", "saved_for_later", "updated_at"))
        locked.cart.save(update_fields=("updated_at",))
        return locked


def merge_guest_cart(*, guest_token, user):
    guest_hash = hash_guest_token(guest_token)
    with transaction.atomic():
        try:
            guest = Cart.objects.select_for_update().get(
                guest_token_hash=guest_hash,
                status=Cart.Status.ACTIVE,
            )
        except Cart.DoesNotExist as error:
            raise CartNotFound(
                "The guest cart token is invalid or inactive."
            ) from error
        customer = get_or_create_customer_cart(user)
        customer = Cart.objects.select_for_update().get(pk=customer.pk)
        customer_items = {
            item.variant_id: item
            for item in CartItem.objects.select_for_update(**row_lock_options())
            .filter(cart=customer)
            .select_related("variant__product__base_unit")
        }
        guest_items = list(
            CartItem.objects.select_for_update(**row_lock_options())
            .filter(cart=guest)
            .select_related("variant__product__base_unit")
        )
        for guest_item in guest_items:
            existing = customer_items.get(guest_item.variant_id)
            quantity = guest_item.quantity
            saved = guest_item.saved_for_later
            if existing:
                quantity += existing.quantity
                saved = existing.saved_for_later and guest_item.saved_for_later
            normalized = validate_variant(
                guest_item.variant,
                quantity,
                check_stock=not saved,
            )
            if existing:
                existing.quantity = normalized
                existing.saved_for_later = saved
                existing.save(
                    update_fields=("quantity", "saved_for_later", "updated_at")
                )
                guest_item.delete()
            else:
                guest_item.cart = customer
                guest_item.quantity = normalized
                guest_item.save(update_fields=("cart", "quantity", "updated_at"))
        if customer.coupon_id is None and guest.coupon_id:
            customer.coupon_id = guest.coupon_id
            customer.save(update_fields=("coupon", "updated_at"))
        guest.status = Cart.Status.MERGED
        guest.merged_into = customer
        guest.guest_token_hash = None
        guest.save(
            update_fields=(
                "status",
                "merged_into",
                "guest_token_hash",
                "updated_at",
            )
        )
        return customer
