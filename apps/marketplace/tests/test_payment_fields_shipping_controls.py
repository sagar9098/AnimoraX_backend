from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.checkout.services.quote import create_checkout_quote
from apps.marketplace.models import (
    CategoryShippingRate,
)
from apps.marketplace.payment_fields import (
    validate_field_schema,
    validate_payment_details,
)
from apps.orders.tests.factories import build_order_setup
from apps.shipping.models import ShippingMethod, ShippingProvider, ShippingZone

pytestmark = pytest.mark.django_db


def test_payment_schema_rejects_secrets_unknown_fields_and_nonfinite_numbers():
    schema = [
        {
            "key": "account_name",
            "label": "Account holder",
            "type": "text",
            "required": True,
        },
        {"key": "reference", "label": "Reference", "type": "number", "required": False},
    ]
    assert validate_payment_details(schema, {"account_name": " Asha "}) == {
        "account_name": "Asha"
    }
    for data in (
        {},
        {"account_name": "Asha", "extra": "bad"},
        {"account_name": "Asha", "reference": "NaN"},
    ):
        with pytest.raises(ValidationError):
            validate_payment_details(schema, data)
    with pytest.raises(ValidationError):
        validate_field_schema([{"key": "card_number", "label": "Card", "type": "text"}])


def test_inactive_shipping_method_does_not_block_provider_fallback():
    data = build_order_setup()
    seller = data["sellers"][0]
    zone = ShippingZone.objects.create(
        seller=seller, name="Inactive sample", countries=["IN"], is_active=False
    )
    ShippingMethod.objects.create(
        seller=seller,
        zone=zone,
        provider=ShippingProvider.objects.first(),
        name="Inactive example",
        kind="flat",
        is_active=False,
    )
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    assert quote.grand_total > 0


def test_category_prices_multiply_quantity_and_store_scope():
    data = build_order_setup()
    provider = ShippingProvider.objects.first()
    for seller in data["sellers"]:
        zone = ShippingZone.objects.create(
            seller=seller, name="Domestic", countries=["IN"]
        )
        ShippingMethod.objects.create(
            seller=seller,
            zone=zone,
            provider=provider,
            name="Category delivery",
            kind="category",
            currency="INR",
        )
        CategoryShippingRate.objects.create(
            seller=seller,
            category=data["variants"][0].product.category,
            currency="INR",
            amount=20,
            multiply_quantity=True,
        )
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    assert quote.shipping_total == Decimal("60.00")
    client = APIClient()
    client.force_authenticate(data["sellers"][0])
    response = client.get("/api/v1/seller/marketplace/category-shipping/")
    assert response.status_code == 200
    assert response.data["data"]["count"] == 1
