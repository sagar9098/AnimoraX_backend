"""Convert a complete quote once, keeping its original pricing for validation."""

from copy import deepcopy
from decimal import ROUND_HALF_UP, Decimal


def checkout_currency(snapshot, sellers, target, payment_method, seller_items):
    from apps.marketplace.models import CurrencyRate

    from .quote import CheckoutUnavailable

    base = snapshot["currency"]
    if not target or target == base:
        return snapshot, sellers
    from apps.marketplace.currency_conversion import conversion_settings

    if not conversion_settings().enabled:
        raise CheckoutUnavailable("Currency conversion is disabled.")
    if payment_method != "online":
        raise CheckoutUnavailable("Alternate currencies require an online payment.")
    rate = CurrencyRate.objects.filter(
        base_currency=base,
        code=target,
        is_active=True,
        checkout_enabled=True,
        decimal_places=2,
    ).first()
    if not rate:
        raise CheckoutUnavailable("This checkout currency is not enabled.")

    def convert(value):
        return (Decimal(value) * rate.rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    original = deepcopy(snapshot)
    for line_index, line in enumerate(snapshot["lines"]):
        for key in ("unit_price", "subtotal", "promotion_discount", "coupon_discount"):
            line[key] = str(convert(line[key]))
        net = convert(
            Decimal(original["lines"][line_index]["subtotal"])
            - Decimal(original["lines"][line_index]["promotion_discount"])
            - Decimal(original["lines"][line_index]["coupon_discount"])
        )
        available_discount = Decimal(line["subtotal"]) - net
        line["promotion_discount"] = str(
            min(Decimal(line["promotion_discount"]), available_discount)
        )
        line["coupon_discount"] = str(
            available_discount - Decimal(line["promotion_discount"])
        )
        components = line.get("tax_components", [])
        for component in components:
            component["amount"] = str(convert(component["amount"]))
        line["tax"] = (
            str(sum((Decimal(row["amount"]) for row in components), Decimal(0)))
            if components
            else str(convert(line["tax"]))
        )
        for promotion in line.get("applied_promotions", []):
            promotion["amount"] = str(convert(promotion["amount"]))
        line["total"] = str(
            Decimal(line["subtotal"])
            - Decimal(line["promotion_discount"])
            - Decimal(line["coupon_discount"])
            + Decimal(line["tax"])
        )
    by_item = {line["item_id"]: line for line in snapshot["lines"]}
    shipping_coupon = snapshot.get("shipping_coupon", {"total": "0", "sellers": {}})
    for key, value in shipping_coupon["sellers"].items():
        shipping_coupon["sellers"][key] = str(convert(value))
    shipping_coupon["total"] = str(
        sum(
            (Decimal(value) for value in shipping_coupon["sellers"].values()),
            Decimal(0),
        )
    )
    for seller in sellers:
        ids = seller_items.get(str(seller["seller"].pk), [])
        lines = [by_item[item] for item in ids]
        seller["merchandise_subtotal"] = sum(
            (Decimal(row["subtotal"]) for row in lines), Decimal(0)
        )
        seller["discount_total"] = sum(
            (
                Decimal(row["promotion_discount"]) + Decimal(row["coupon_discount"])
                for row in lines
            ),
            Decimal(0),
        ) + Decimal(shipping_coupon["sellers"].get(str(seller["seller"].pk), "0"))
        seller["tax_total"] = sum((Decimal(row["tax"]) for row in lines), Decimal(0))
        seller["shipping_total"] = convert(seller["shipping_total"])
        seller["grand_total"] = (
            seller["merchandise_subtotal"]
            - seller["discount_total"]
            + seller["tax_total"]
            + seller["shipping_total"]
        )
        for option in seller["shipping_options"]:
            option["rate"] = str(convert(option["rate"]))
            option["currency"] = target
    for total, line_key in (
        ("subtotal", "subtotal"),
        ("item_discount", "promotion_discount"),
        ("coupon_discount", "coupon_discount"),
        ("tax", "tax"),
    ):
        snapshot[total] = str(
            sum((Decimal(row[line_key]) for row in snapshot["lines"]), Decimal(0))
        )
    snapshot["total_discount"] = str(
        Decimal(snapshot["item_discount"]) + Decimal(snapshot["coupon_discount"])
    )
    snapshot["grand_total"] = str(
        Decimal(snapshot["subtotal"])
        - Decimal(snapshot["total_discount"])
        + Decimal(snapshot["tax"])
    )
    if any(
        Decimal(line["unit_price"]) > Decimal("9999999999.99")
        for line in snapshot["lines"]
    ):
        raise CheckoutUnavailable(
            "Converted unit prices exceed supported checkout limits."
        )
    if any(
        abs(Decimal(snapshot[key])) > Decimal("999999999999.99")
        for key in ("subtotal", "total_discount", "tax", "grand_total")
    ):
        raise CheckoutUnavailable("Converted totals exceed supported checkout limits.")
    if (
        Decimal(snapshot["grand_total"]) + sum(row["shipping_total"] for row in sellers)
        <= 0
    ):
        raise CheckoutUnavailable("The converted amount is too small for checkout.")
    snapshot["currency"] = target
    snapshot["exchange"] = {
        "base_currency": base,
        "currency": target,
        "rate": str(rate.rate),
    }
    snapshot["base_pricing"] = original
    return snapshot, sellers
