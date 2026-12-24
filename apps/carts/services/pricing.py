from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from django.db.models import F, Q
from django.utils import timezone

from apps.catalogue.services.tax import TaxResolver
from apps.promotions.models import Coupon, CouponUsage, DiscountType, Promotion
from apps.storefront.currency import get_store_currency

MONEY = Decimal("0.01")


class PricingError(Exception):
    pass


class CouponInvalid(PricingError):
    pass


class CouponProductsInvalid(CouponInvalid):
    pass


def money(value):
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def allocate_discount(amount, bases):
    """Split cents proportionally without negative or oversized final shares."""
    total = sum(bases, Decimal(0))
    if not total or not amount:
        return [Decimal("0.00") for _ in bases]
    quotas = [amount * base / total for base in bases]
    shares = [quota.quantize(MONEY, rounding=ROUND_DOWN) for quota in quotas]
    pennies = int((amount - sum(shares, Decimal(0))) / MONEY)
    ranked = sorted(
        range(len(bases)), key=lambda i: quotas[i] - shares[i], reverse=True
    )
    for index in ranked[:pennies]:
        shares[index] += MONEY
    return shares


def _discount(discount_type, value, amount, maximum=None, multiplier=1):
    if discount_type == DiscountType.PERCENTAGE:
        result = amount * Decimal(value) / Decimal("100")
    else:
        result = Decimal(value) * Decimal(multiplier)
    if maximum is not None:
        result = min(result, Decimal(maximum))
    return min(amount, money(result))


def active_promotions(now=None):
    from apps.marketplace.policies import business_settings

    now = now or timezone.now()
    clock = timezone.localtime(now).time()
    return (
        Promotion.objects.filter(is_active=True, approval_status="approved")
        .exclude(
            Q(kind="clearance")
            if not business_settings().clearance_enabled
            else Q(pk__isnull=True)
        )
        .filter(Q(starts_at__isnull=True) | Q(starts_at__lte=now))
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gte=now))
        .filter(
            Q(daily_start__isnull=True, daily_end__isnull=True)
            | Q(daily_start__lte=clock, daily_end__gte=clock)
            | (
                Q(daily_start__gt=F("daily_end"))
                & (Q(daily_start__lte=clock) | Q(daily_end__gte=clock))
            )
        )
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
    if coupon.customer_id and (not user or user.pk != coupon.customer_id):
        raise CouponInvalid("This coupon is reserved for another customer.")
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
        .prefetch_related("variant__product__taxes")
        .order_by("created_at", "pk")
    )
    promotions = list(active_promotions())
    lines = []
    subtotal = Decimal("0.00")
    item_discount_total = Decimal("0.00")
    from apps.marketplace.policies import business_settings

    business = business_settings()
    wholesale_enabled = business.wholesale_enabled
    for item in items:
        unit_price = money(item.variant.selling_price)
        from apps.marketplace.models import WholesalePrice

        if wholesale_enabled:
            tier = (
                WholesalePrice.objects.filter(
                    variant=item.variant,
                    is_active=True,
                    minimum_quantity__lte=item.quantity,
                )
                .order_by("-minimum_quantity")
                .first()
            )
            if tier:
                unit_price = min(unit_price, money(tier.unit_price))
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
    from apps.marketplace.referrals import apply_customer_referral_discount

    item_discount_total += apply_customer_referral_discount(cart, lines)
    item_discount_total = money(item_discount_total)
    selected_products = None
    if cart.coupon_id and cart.coupon.product_scope == Coupon.ProductScope.SELECTED:
        if cart.coupon.applies_to != "merchandise":
            raise CouponInvalid("Selected-product coupons cannot discount shipping.")
        selected_products = set(cart.coupon.products.values_list("pk", flat=True))
    eligible_lines = [
        line
        for line in lines
        if (
            not cart.coupon_id
            or not cart.coupon.seller_id
            or line["item"].variant.product.seller_id == cart.coupon.seller_id
        )
        and (
            selected_products is None
            or line["item"].variant.product_id in selected_products
        )
    ]
    coupon_base = money(
        sum((line["net_before_coupon"] for line in eligible_lines), Decimal("0"))
    )
    coupon_discount = Decimal("0.00")
    if cart.coupon_id:
        if selected_products is not None and not eligible_lines:
            raise CouponProductsInvalid(
                "This coupon applies only to selected products. "
                "Add an eligible product to your cart."
            )
        if cart.coupon.seller_id and not eligible_lines:
            raise CouponInvalid("This coupon applies only to its issuing store.")
        validate_coupon(cart.coupon, coupon_base, cart.user)
        coupon_discount = (
            Decimal("0.00")
            if cart.coupon.applies_to == "shipping"
            else _discount(
                cart.coupon.discount_type,
                cart.coupon.value,
                coupon_base,
                cart.coupon.maximum_discount,
            )
        )

    tax_total = Decimal("0.00")
    coupon_shares = dict(
        zip(
            (id(line) for line in eligible_lines),
            allocate_discount(
                coupon_discount, [line["net_before_coupon"] for line in eligible_lines]
            ),
            strict=True,
        )
    )
    for line in lines:
        coupon_share = coupon_shares.get(id(line), Decimal("0.00"))
        from apps.marketplace.tax_policies import price_tax_line, product_tax_components

        price_tax_line(
            line,
            coupon_share,
            product_tax_components(line["item"].variant.product, resolver, business),
        )
        tax_total += line["tax"]

    tax_total = money(tax_total)
    subtotal = money(sum((line["subtotal"] for line in lines), Decimal(0)))
    item_discount_total = money(
        sum((line["promotion_discount"] for line in lines), Decimal(0))
    )
    coupon_discount = money(
        sum((line["coupon_discount"] for line in lines), Decimal(0))
    )
    total_discount = money(item_discount_total + coupon_discount)

    grand_total = money(subtotal - total_discount + tax_total)
    return {
        "coupon_policy": {
            "id": str(cart.coupon_id),
            "product_scope": cart.coupon.product_scope,
            "products": sorted(str(pk) for pk in selected_products)
            if selected_products is not None
            else [],
            "applies_to": cart.coupon.applies_to,
            "value": str(Decimal(cart.coupon.value).quantize(Decimal("0.01"))),
            "discount_type": cart.coupon.discount_type,
            "cost_bearer": cart.coupon.cost_bearer,
        }
        if cart.coupon_id
        else {},
        "currency": get_store_currency(),
        "subtotal": subtotal,
        "item_discount": item_discount_total,
        "coupon_discount": coupon_discount,
        "total_discount": total_discount,
        "tax": tax_total,
        "grand_total": grand_total,
        "lines": lines,
    }
