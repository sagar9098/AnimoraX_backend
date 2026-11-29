from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q
from django.utils import timezone

from apps.catalogue.services.tax import TaxResolver
from apps.promotions.models import CouponUsage, DiscountType, Promotion
from apps.storefront.currency import get_store_currency

MONEY = Decimal("0.01")


class PricingError(Exception):
    pass


class CouponInvalid(PricingError):
    pass


def money(value):
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def _discount(discount_type, value, amount, maximum=None, multiplier=1):
    if discount_type == DiscountType.PERCENTAGE:
        result = amount * Decimal(value) / Decimal("100")
    else:
        result = Decimal(value) * Decimal(multiplier)
    if maximum is not None:
        result = min(result, Decimal(maximum))
    return min(amount, money(result))


def active_promotions(now=None):
    now = now or timezone.now()
    return (
        Promotion.objects.filter(is_active=True)
        .filter(Q(starts_at__isnull=True) | Q(starts_at__lte=now))
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gte=now))
        .prefetch_related("categories", "products", "sellers")
    )


def _promotion_applies(promotion, item):
    product = item.variant.product
    if item.quantity < promotion.minimum_quantity:
        return False
    if promotion.scope == Promotion.Scope.ALL:
        return True
    if promotion.scope == Promotion.Scope.CATEGORY:
        return promotion.categories.filter(id=product.category_id).exists()
    if promotion.scope == Promotion.Scope.PRODUCT:
        return promotion.products.filter(id=product.id).exists()
    if promotion.scope == Promotion.Scope.SELLER:
        return promotion.sellers.filter(id=product.seller_id).exists()
    return False


def _line_promotion_discount(item, line_subtotal, promotions):
    eligible = [
        promotion for promotion in promotions if _promotion_applies(promotion, item)
    ]
    if not eligible:
        return Decimal("0.00"), []
    selected = (
        [promotion for promotion in eligible if promotion.is_stackable]
        if eligible[0].is_stackable
        else [eligible[0]]
    )
    remaining = line_subtotal
    total = Decimal("0.00")
    applied = []
    for promotion in selected:
        discount = _discount(
            promotion.discount_type,
            promotion.value,
            remaining,
            promotion.maximum_discount,
            item.quantity,
        )
        if discount:
            total += discount
            remaining -= discount
            applied.append(
                {
                    "id": str(promotion.id),
                    "name": promotion.name,
                    "amount": discount,
                }
            )
    return money(total), applied


def validate_coupon(coupon, amount, user=None, now=None):
    now = now or timezone.now()
    if not coupon.is_active:
        raise CouponInvalid("This coupon is inactive.")
    if coupon.starts_at and coupon.starts_at > now:
        raise CouponInvalid("This coupon is not active yet.")
    if coupon.ends_at and coupon.ends_at < now:
        raise CouponInvalid("This coupon has expired.")
    if amount < coupon.minimum_order_amount:
        raise CouponInvalid(
            f"A minimum order amount of {coupon.minimum_order_amount} is required."
        )
    if (
        coupon.total_usage_limit is not None
        and coupon.usages.count() >= coupon.total_usage_limit
    ):
        raise CouponInvalid("This coupon has reached its usage limit.")
    if (
        user
        and coupon.per_user_limit is not None
        and CouponUsage.objects.filter(coupon=coupon, user=user).count()
        >= coupon.per_user_limit
    ):
        raise CouponInvalid("This coupon has reached your usage limit.")


def calculate_cart_total(cart, destination=None):
    """Price the cart. ``destination`` (an address snapshot) selects tax rules;
    without it the tax category's default rate is used as an estimate."""
    resolver = TaxResolver(destination)
    items = list(
        cart.items.filter(saved_for_later=False)
        .select_related(
            "variant__product__category__tax_category",
            "variant__product__seller",
        )
        .prefetch_related("variant__product")
    )
    promotions = list(active_promotions())
    lines = []
    subtotal = Decimal("0.00")
    item_discount_total = Decimal("0.00")
    for item in items:
        unit_price = money(item.variant.selling_price)
        line_subtotal = money(unit_price * item.quantity)
        discount, applied = _line_promotion_discount(
            item,
            line_subtotal,
            promotions,
        )
        line_net = line_subtotal - discount
        subtotal += line_subtotal
        item_discount_total += discount
        lines.append(
            {
                "item": item,
                "unit_price": unit_price,
                "subtotal": line_subtotal,
                "promotion_discount": discount,
                "applied_promotions": applied,
                "net_before_coupon": line_net,
            }
        )
    subtotal = money(subtotal)
    item_discount_total = money(item_discount_total)
    coupon_base = subtotal - item_discount_total
    coupon_discount = Decimal("0.00")
    if cart.coupon_id:
        validate_coupon(cart.coupon, coupon_base, cart.user)
        coupon_discount = _discount(
            cart.coupon.discount_type,
            cart.coupon.value,
            coupon_base,
            cart.coupon.maximum_discount,
        )

    tax_total = Decimal("0.00")
    allocated_coupon = Decimal("0.00")
    for index, line in enumerate(lines):
        if coupon_base and coupon_discount:
            if index == len(lines) - 1:
                coupon_share = coupon_discount - allocated_coupon
            else:
                coupon_share = money(
                    coupon_discount * line["net_before_coupon"] / coupon_base
                )
                allocated_coupon += coupon_share
        else:
            coupon_share = Decimal("0.00")
        taxable = max(
            Decimal("0.00"),
            line["net_before_coupon"] - coupon_share,
        )
        tax_category = line["item"].variant.product.category.tax_category
        tax_rate = resolver.rate_for(tax_category)
        tax = money(taxable * tax_rate / Decimal("100"))
        line["tax_rate"] = tax_rate
        tax_total += tax
        line["coupon_discount"] = coupon_share
        line["tax"] = tax
        line["total"] = money(taxable + tax)

    tax_total = money(tax_total)
    total_discount = money(item_discount_total + coupon_discount)
    grand_total = money(subtotal - total_discount + tax_total)
    return {
        "currency": get_store_currency(),
        "subtotal": subtotal,
        "item_discount": item_discount_total,
        "coupon_discount": coupon_discount,
        "total_discount": total_discount,
        "tax": tax_total,
        "grand_total": grand_total,
        "lines": lines,
    }
