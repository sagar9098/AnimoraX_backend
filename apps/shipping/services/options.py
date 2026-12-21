from decimal import Decimal

from apps.shipping.models import ShippingMethod, ShippingQuote

from .packages import package_snapshot
from .provider_selector import NoShippingProviderAvailable, select_shipping_quote


def checkout_shipping_options(
    *,
    warehouse,
    destination,
    weight,
    declared_value,
    currency,
    choice="",
    items=None,
    customs_items=(),
    **kwargs,
):
    """Recalculate carrier prices; buyer choices are identifiers, never amounts."""
    from apps.shipping.providers.base import ShippingRequest

    from .provider_selector import _candidate_providers

    request = ShippingRequest(
        warehouse=warehouse, destination=destination, weight=weight
    )
    candidates = _candidate_providers(request)
    configured = ShippingMethod.objects.filter(
        seller=warehouse.seller, is_active=True, zone__is_active=True
    )
    methods = list(
        configured.filter(is_active=True, zone__is_active=True)
        .select_related("zone", "provider")
        .prefetch_related("rates")
    )
    options = []
    selected = None
    for provider, _ in candidates:
        applicable = [
            m
            for m in methods
            if m.provider_id == provider.id
            and m.zone.matches(destination)
            and m.currency == currency
            and declared_value >= m.minimum_order
        ]
        if configured.exists() and not applicable:
            continue
        for method in applicable or [None]:
            try:
                carrier_quote = select_shipping_quote(
                    warehouse=warehouse,
                    destination=destination,
                    weight=weight,
                    declared_value=declared_value,
                    currency=currency,
                    provider_id=provider.id,
                    service_code=method.service_code if method else "",
                    items=customs_items,
                    **kwargs,
                )
            except NoShippingProviderAvailable:
                continue
            amount = carrier_quote.rate
            if method and method.kind == ShippingMethod.Kind.CATEGORY:
                from apps.marketplace.models import CategoryShippingRate

                category_ids = {
                    item.variant.product.category_id
                    for item in items or []
                    if item.variant.requires_shipping
                }
                rules = {
                    rule.category_id: rule
                    for rule in CategoryShippingRate.objects.filter(
                        seller=warehouse.seller,
                        currency=currency,
                        is_active=True,
                        category_id__in=category_ids,
                    )
                }
                if not category_ids or set(rules) != category_ids:
                    continue
                amount = Decimal("0.00")
                counted = set()
                for item in items:
                    if not item.variant.requires_shipping:
                        continue
                    rule = rules[item.variant.product.category_id]
                    if rule.multiply_quantity:
                        amount += rule.amount * item.quantity
                    elif rule.category_id not in counted:
                        amount += rule.amount
                        counted.add(rule.category_id)
                amount = amount.quantize(Decimal("0.01"))
            if method and method.kind == ShippingMethod.Kind.FREE:
                amount = Decimal("0.00")
            elif method and method.kind == ShippingMethod.Kind.FLAT:
                rate = next(
                    (
                        r
                        for r in method.rates.all()
                        if r.is_active
                        and r.minimum_weight <= weight
                        and (r.maximum_weight is None or weight <= r.maximum_weight)
                    ),
                    None,
                )
                if rate is None:
                    continue
                amount = (rate.amount + rate.per_kg * weight).quantize(Decimal("0.01"))
            key = str(method.id) if method else str(provider.id)
            quote = (
                carrier_quote
                if method is None
                else ShippingQuote.objects.create(
                    service_code=method.service_code,
                    provider=provider,
                    account=carrier_quote.account,
                    method=method,
                    request_id=carrier_quote.request_id,
                    warehouse=warehouse,
                    seller=warehouse.seller,
                    destination=carrier_quote.destination,
                    rate=amount,
                    currency=currency,
                    estimated_days=carrier_quote.estimated_days,
                    supports_cod=carrier_quote.supports_cod,
                    selection_reason="buyer_choice"
                    if choice == key
                    else carrier_quote.selection_reason,
                    expires_at=carrier_quote.expires_at,
                    package_snapshot=package_snapshot(
                        weight,
                        kwargs.get("length"),
                        kwargs.get("width"),
                        kwargs.get("height"),
                    ),
                )
            )
            options.append(
                {
                    "key": key,
                    "provider_code": provider.code,
                    "name": method.name if method else provider.name,
                    "rate": str(amount),
                    "currency": currency,
                    "estimated_days": quote.estimated_days,
                }
            )
            if (selected is None and not choice) or choice == key:
                selected = quote
    if selected is None:
        raise NoShippingProviderAvailable(
            "The selected shipping option is unavailable."
        )
    return selected, options
