from apps.shipping.providers.base import ShippingProviderError


def warehouse_address(warehouse):
    return {
        **{
            key: getattr(warehouse, key)
            for key in (
                "address_line_1",
                "address_line_2",
                "city",
                "state",
                "postal_code",
                "country_code",
            )
        },
        "recipient_name": warehouse.name,
        "mobile_number": warehouse.seller.mobile_number or "",
        "email": warehouse.seller.email,
    }


def package_snapshot(weight, length=None, width=None, height=None):
    return {
        "weight": str(weight),
        "dimensions": {
            key: str(value) if value else None
            for key, value in (("length", length), ("width", width), ("height", height))
        },
        "weight_unit": "kg",
        "dimension_unit": "cm",
    }


def customs_for_items(items, origin, destination, currency="INR", incoterm="DAP"):
    if (
        origin.get("country_code", "").upper()
        == destination.get("country_code", "").upper()
    ):
        return {}
    lines = []
    for item in items:
        if not item.get("hs_code") or not item.get("country_of_origin"):
            raise ShippingProviderError("customs_information_required")
        lines.append(
            {
                key: item[key]
                for key in (
                    "name",
                    "quantity",
                    "unit_price",
                    "hs_code",
                    "country_of_origin",
                    "weight",
                )
            }
        )
    if incoterm not in {"DAP", "DDP"}:
        raise ShippingProviderError("invalid_incoterm")
    return {
        "incoterm": incoterm,
        "currency": currency,
        "export_reason": "sale",
        "items": lines,
    }
