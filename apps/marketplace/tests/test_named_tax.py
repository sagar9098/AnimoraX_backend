from decimal import Decimal

import pytest

from apps.carts.services.pricing import calculate_cart_total
from apps.checkout.services.quote import create_checkout_quote
from apps.marketplace.models import NamedTax
from apps.orders.services.creation import create_order_from_quote
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("included", [False, True])
def test_multiple_named_taxes_balance_and_order_snapshot(included):
    data = build_order_setup()
    category = data["variants"][0].product.category.tax_category
    NamedTax.objects.create(
        tax_category=category,
        name="Local tax",
        code="local",
        rate=5,
        is_included=included,
    )
    NamedTax.objects.create(
        tax_category=category,
        name="Regional tax",
        code="regional",
        rate=10,
        is_included=included,
    )
    pricing = calculate_cart_total(data["cart"])
    for line in pricing["lines"]:
        assert (
            line["subtotal"]
            - line["promotion_discount"]
            - line["coupon_discount"]
            + line["tax"]
            == line["total"]
        )
        assert (
            sum(Decimal(component["amount"]) for component in line["tax_components"])
            == line["tax"]
        )
        if included:
            assert (
                line["total"]
                == line["item"].variant.selling_price * line["item"].quantity
            )
    assert (
        pricing["subtotal"] - pricing["total_discount"] + pricing["tax"]
        == pricing["grand_total"]
    )
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    order, _ = create_order_from_quote(
        user=data["customer"], quote_id=quote.pk, idempotency_key="named-taxes"
    )
    item = order.seller_orders.first().items.first()
    assert len(item.tax_components) == 2
    NamedTax.objects.filter(tax_category=category).update(rate=1)
    item.refresh_from_db()
    assert {component["rate"] for component in item.tax_components} == {"5.00", "10.00"}


def test_named_tax_country_and_state_matching():
    data = build_order_setup()
    category = data["variants"][0].product.category.tax_category
    NamedTax.objects.create(
        tax_category=category, name="Country", code="sales", rate=5, country_code="IN"
    )
    NamedTax.objects.create(
        tax_category=category,
        name="State",
        code="sales",
        rate=7,
        country_code="IN",
        state="Rajasthan",
    )
    pricing = calculate_cart_total(data["cart"], destination=data["address"].snapshot())
    assert all(line["tax_rate"] == 7 for line in pricing["lines"])
