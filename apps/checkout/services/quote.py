from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.billing_profile import billing_address_snapshot
from apps.carts.models import Cart
from apps.carts.services.cart import CartError, validate_variant
from apps.carts.services.pricing import CouponInvalid, calculate_cart_total, money
from apps.inventory.models import Inventory, Warehouse
from apps.shipping.services.options import checkout_shipping_options
from apps.shipping.services.provider_selector import (
    NoShippingProviderAvailable,
)

from ..models import CheckoutQuote, CheckoutSellerQuote


class CheckoutError(Exception):
    pass


class CheckoutOwnershipError(CheckoutError):
    pass


class CheckoutUnavailable(CheckoutError):
    pass


def _warehouse_for_items(seller, items):
    warehouses = Warehouse.objects.filter(
        seller=seller,
        is_active=True,
    ).order_by("-is_default", "name")
    for warehouse in warehouses:
        balances = {
            balance.variant_id: balance
            for balance in Inventory.objects.filter(
                warehouse=warehouse,
                variant_id__in=[item.variant_id for item in items],
            )
        }
        if len(balances) != len(items):
            continue
        if all(
            balances[item.variant_id].allow_backorder
            or balances[item.variant_id].available_quantity >= item.quantity
            for item in items
        ):
            return warehouse
    raise CheckoutUnavailable(
        f"No single active warehouse can fulfil seller {seller.id}."
    )


def _json_pricing(pricing):
    return {
        "coupon_policy": pricing.get("coupon_policy", {}),
        "currency": pricing["currency"],
        "subtotal": str(pricing["subtotal"]),
        "item_discount": str(pricing["item_discount"]),
        "coupon_discount": str(pricing["coupon_discount"]),
        "total_discount": str(pricing["total_discount"]),
        "tax": str(pricing["tax"]),
        "grand_total": str(pricing["grand_total"]),
        "lines": [
            {
                "item_id": str(line["item"].id),
                "variant_id": str(line["item"].variant_id),
                "quantity": str(line["item"].quantity),
                "unit_price": str(line["unit_price"]),
                "subtotal": str(line["subtotal"]),
                "promotion_discount": str(line["promotion_discount"]),
                "coupon_discount": str(line["coupon_discount"]),
                "tax_rate": str(line["tax_rate"]),
                "tax_components": line.get("tax_components", []),
                "tax": str(line["tax"]),
                "total": str(line["total"]),
                "applied_promotions": [
                    {
                        **promotion,
                        "amount": str(promotion["amount"]),
                    }
                    for promotion in line["applied_promotions"]
                ],
            }
            for line in pricing["lines"]
        ],
    }


def _shipping_dimensions(items):
    weight = Decimal("0.000")
    lengths = []
    widths = []
    heights = []
    requires_shipping = False
    for item in items:
        variant = item.variant
        if not variant.requires_shipping:
            continue
        requires_shipping = True
        if variant.weight is None or variant.weight <= 0:
            raise CheckoutUnavailable(
                f"Variant {variant.sku} requires a positive shipping weight."
            )
        weight += variant.weight * item.quantity
        if variant.length:
            lengths.append(variant.length)
        if variant.width:
            widths.append(variant.width)
        if variant.height:
            heights.append(variant.height * item.quantity)
    return {
        "requires_shipping": requires_shipping,
        "weight": weight,
        "length": max(lengths) if lengths else None,
        "width": max(widths) if widths else None,
        "height": sum(heights) if heights else None,
    }


def create_checkout_quote(
    *,
    user,
    cart,
    address,
    payment_method,
    shipping_choices=None,
    collection_warehouse=None,
    billing_address=None,
    currency=None,
):
    cart_status = (
        Cart.Status.POS
        if payment_method in {"pos_cash", "pos_card", "pos_bank"}
        and collection_warehouse is not None
        else Cart.Status.ACTIVE
    )
    if cart.user_id != user.id or cart.status != cart_status:
        raise CheckoutOwnershipError("Use your active customer cart.")
    if address.user_id != user.id:
        raise CheckoutOwnershipError("Use an address owned by this customer.")
    if billing_address and billing_address.user_id != user.id:
        raise CheckoutOwnershipError("Use your own billing address.")
    from apps.marketplace.policies import business_settings

    config = business_settings()
    if config.maintenance_enabled and payment_method not in {
        "pos_cash",
        "pos_card",
        "pos_bank",
    }:
        raise CheckoutUnavailable(config.maintenance_message)
    if payment_method == "cod" and not config.cod_enabled:
        raise CheckoutUnavailable("Cash on delivery is disabled.")
    if payment_method == "online" and not config.online_payment_enabled:
        raise CheckoutUnavailable("Online payments are disabled.")
    if payment_method == "wallet" and not config.wallet_enabled:
        raise CheckoutUnavailable("Wallet payments are disabled.")
    if payment_method == "offline" and not config.offline_payment_enabled:
        raise CheckoutUnavailable("Offline payments are disabled.")
    items = list(
        cart.items.filter(saved_for_later=False).select_related(
            "variant__product__seller",
            "variant__product__base_unit",
            "variant__product__category__tax_category",
        )
    )
    from apps.marketplace.models import DigitalAsset

    if (
        payment_method == "cod"
        and DigitalAsset.objects.filter(
            variant_id__in=[item.variant_id for item in items], is_active=True
        ).exists()
    ):
        raise CheckoutUnavailable("Digital products require prepaid payment.")
    if not items:
        raise CheckoutUnavailable("The active cart is empty.")
    try:
        for item in items:
            validate_variant(item.variant, item.quantity, check_stock=True)
    except CartError as error:
        raise CheckoutUnavailable(str(error)) from error
    try:
        pricing = calculate_cart_total(cart, destination=address.snapshot())
    except CouponInvalid as error:
        raise CheckoutUnavailable(str(error)) from error
    pricing_snapshot = _json_pricing(pricing)
    if pricing["grand_total"] < config.minimum_order_amount:
        raise CheckoutUnavailable(
            f"The minimum order amount is {config.minimum_order_amount}."
        )
    line_by_item = {line["item"].id: line for line in pricing["lines"]}
    items_by_seller = defaultdict(list)
    for item in items:
        items_by_seller[item.variant.product.seller].append(item)

    seller_data = []
    shipping_total = Decimal("0.00")
    for seller, seller_items in items_by_seller.items():
        warehouse = collection_warehouse or _warehouse_for_items(seller, seller_items)
        if warehouse.seller_id != seller.id or not warehouse.is_active:
            raise CheckoutUnavailable(
                "Choose an active warehouse belonging to the seller."
            )
        if collection_warehouse:
            for item in seller_items:
                stock = Inventory.objects.filter(
                    warehouse=warehouse, variant=item.variant
                ).first()
                if not stock or (
                    not stock.allow_backorder
                    and stock.available_quantity < item.quantity
                ):
                    raise CheckoutUnavailable(
                        "The selected warehouse cannot fulfil this counter sale."
                    )
        dimensions = (
            _shipping_dimensions(seller_items)
            if collection_warehouse is None
            else {
                "requires_shipping": False,
                "weight": 0,
                "length": None,
                "width": None,
                "height": None,
            }
        )
        if warehouse.country_code.upper() != address.country_code.upper():
            for item in seller_items:
                if item.variant.requires_shipping and (
                    not item.variant.hs_code
                    or not item.variant.country_of_origin
                    or any(
                        getattr(item.variant, dimension) is None
                        or getattr(item.variant, dimension) <= 0
                        for dimension in ("length", "width", "height")
                    )
                ):
                    raise CheckoutUnavailable(
                        f"Variant {item.variant.sku} needs customs information "
                        "and package dimensions for international delivery."
                    )
        seller_lines = [line_by_item[item.id] for item in seller_items]
        merchandise = money(sum(line["subtotal"] for line in seller_lines))
        from apps.marketplace.models import StoreSettings

        store = StoreSettings.objects.filter(seller=seller).first()
        if store and merchandise < store.minimum_order_amount:
            raise CheckoutUnavailable(
                f"This store requires a minimum order of {store.minimum_order_amount}."
            )
        discounts = money(
            sum(
                line["promotion_discount"] + line["coupon_discount"]
                for line in seller_lines
            )
        )
        tax = money(sum(line["tax"] for line in seller_lines))
        shipping_quote = None
        shipping_options = []
        shipping_amount = Decimal("0.00")
        if dimensions["requires_shipping"] and collection_warehouse is None:
            try:
                shipping_quote, shipping_options = checkout_shipping_options(
                    items=seller_items,
                    customs_items=tuple(
                        {
                            "name": line["item"].variant.product.name,
                            "sku": line["item"].variant.sku,
                            "quantity": str(line["item"].quantity),
                            "unit_price": str(
                                (
                                    line["subtotal"]
                                    - line["promotion_discount"]
                                    - line["coupon_discount"]
                                )
                                / line["item"].quantity
                            ),
                            "weight": str(line["item"].variant.weight),
                            "hs_code": line["item"].variant.hs_code,
                            "country_of_origin": line["item"].variant.country_of_origin,
                        }
                        for line in seller_lines
                        if line["item"].variant.requires_shipping
                    ),
                    warehouse=warehouse,
                    destination=address.snapshot(),
                    weight=dimensions["weight"],
                    length=dimensions["length"],
                    width=dimensions["width"],
                    height=dimensions["height"],
                    declared_value=merchandise - discounts,
                    cod=payment_method == "cod",
                    currency=pricing["currency"],
                    choice=(shipping_choices or {}).get(str(seller.id), ""),
                )
            except NoShippingProviderAvailable as error:
                raise CheckoutUnavailable(
                    f"No shipping option is available for seller {seller.id}."
                ) from error
            shipping_amount = money(shipping_quote.rate)
            if shipping_quote.currency.upper() != pricing["currency"].upper():
                raise CheckoutUnavailable("Shipping currency does not match the cart.")
        shipping_total += shipping_amount
        seller_data.append(
            {
                "seller": seller,
                "warehouse": warehouse,
                "shipping_quote": shipping_quote,
                "shipping_options": shipping_options,
                "merchandise_subtotal": merchandise,
                "discount_total": discounts,
                "tax_total": tax,
                "shipping_total": shipping_amount,
                "grand_total": money(merchandise - discounts + tax + shipping_amount),
            }
        )

    shipping_total = money(shipping_total)
    shipping_coupon = {"total": "0.00", "sellers": {}}
    if cart.coupon_id and cart.coupon.applies_to == "shipping":
        from apps.carts.services.pricing import _discount

        eligible = [
            row
            for row in seller_data
            if not cart.coupon.seller_id or row["seller"].pk == cart.coupon.seller_id
        ]
        base = sum((row["shipping_total"] for row in eligible), Decimal("0.00"))
        discount = _discount(
            cart.coupon.discount_type,
            cart.coupon.value,
            base,
            cart.coupon.maximum_discount,
        )
        allocated = Decimal("0.00")
        for index, row in enumerate(eligible):
            share = (
                discount - allocated
                if index == len(eligible) - 1
                else money(discount * row["shipping_total"] / base)
                if base
                else Decimal("0.00")
            )
            share = min(row["shipping_total"], share)
            allocated += share
            row["discount_total"] += share
            row["grand_total"] -= share
            shipping_coupon["sellers"][str(row["seller"].pk)] = str(share)
        shipping_coupon["total"] = str(allocated)
    pricing_snapshot["shipping_coupon"] = shipping_coupon
    from .currency import checkout_currency

    pricing_snapshot, seller_data = checkout_currency(
        pricing_snapshot,
        seller_data,
        currency,
        payment_method,
        {
            str(seller.pk): [str(item.pk) for item in rows]
            for seller, rows in items_by_seller.items()
        },
    )
    shipping_coupon = pricing_snapshot["shipping_coupon"]
    shipping_total = sum(
        (row["shipping_total"] for row in seller_data), Decimal("0.00")
    )
    with transaction.atomic():
        quote = CheckoutQuote.objects.create(
            user=user,
            cart=cart,
            address=address,
            address_snapshot=address.snapshot(),
            billing_address_snapshot=billing_address_snapshot(
                billing_address or address, user
            ),
            pricing_snapshot=pricing_snapshot,
            currency=pricing_snapshot["currency"],
            subtotal=Decimal(pricing_snapshot["subtotal"]),
            discount_total=Decimal(pricing_snapshot["total_discount"])
            + Decimal(shipping_coupon["total"]),
            tax_total=Decimal(pricing_snapshot["tax"]),
            shipping_total=shipping_total,
            grand_total=money(
                Decimal(pricing_snapshot["grand_total"])
                + shipping_total
                - Decimal(shipping_coupon["total"])
            ),
            payment_method=payment_method,
            expires_at=timezone.now()
            + timedelta(
                minutes=getattr(
                    settings,
                    "CHECKOUT_QUOTE_TTL_MINUTES",
                    10,
                )
            ),
        )
        CheckoutSellerQuote.objects.bulk_create(
            [CheckoutSellerQuote(checkout_quote=quote, **data) for data in seller_data]
        )
    return CheckoutQuote.objects.prefetch_related(
        "seller_quotes__seller",
        "seller_quotes__warehouse",
        "seller_quotes__shipping_quote__provider",
    ).get(pk=quote.pk)
