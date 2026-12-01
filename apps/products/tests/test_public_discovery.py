from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.catalogue.models import (
    Attribute,
    AttributeValue,
    Brand,
    Category,
    CategoryAttribute,
    Unit,
)
from apps.inventory.models import Inventory, Warehouse
from apps.products.models import (
    Product,
    ProductVariant,
    ProductVariantAttribute,
    SearchQueryEvent,
    SearchSynonym,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def discovery_catalogue():
    seller = User.objects.create_user(
        email="discovery-seller@example.com",
        password="Strong-test-password-123",
    )
    parent = Category.objects.create(name="Clothing", slug="clothing")
    child = Category.objects.create(
        name="Shirts",
        slug="shirts",
        parent=parent,
    )
    unit = Unit.objects.create(
        name="Discovery piece",
        code="discovery-piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
    )
    first_brand = Brand.objects.create(name="Alpha", slug="alpha")
    second_brand = Brand.objects.create(name="Beta", slug="beta")
    colour = Attribute.objects.create(
        name="Discovery colour",
        code="discovery-colour",
        data_type=Attribute.DataType.COLOUR,
    )
    red = AttributeValue.objects.create(attribute=colour, value="red")
    blue = AttributeValue.objects.create(attribute=colour, value="blue")
    for category in (parent, child):
        CategoryAttribute.objects.create(
            category=category,
            attribute=colour,
            is_variant=True,
            is_filterable=True,
        )

    first = Product.objects.create(
        seller=seller,
        category=parent,
        brand=first_brand,
        base_unit=unit,
        name="Red coat",
        slug="red-coat",
        description="Warm red coat",
        status=Product.Status.APPROVED,
    )
    second = Product.objects.create(
        seller=seller,
        category=child,
        brand=second_brand,
        base_unit=unit,
        name="Blue shirt",
        slug="blue-shirt",
        description="Cool blue shirt",
        status=Product.Status.APPROVED,
    )
    first_variant = ProductVariant.objects.create(
        product=first,
        sku="DISC-RED",
        mrp="120.00",
        selling_price="100.00",
        is_default=True,
    )
    second_variant = ProductVariant.objects.create(
        product=second,
        sku="DISC-BLUE",
        mrp="60.00",
        selling_price="50.00",
        is_default=True,
    )
    ProductVariantAttribute.objects.create(
        variant=first_variant,
        attribute=colour,
        attribute_value=red,
    )
    ProductVariantAttribute.objects.create(
        variant=second_variant,
        attribute=colour,
        attribute_value=blue,
    )
    warehouse = Warehouse.objects.create(
        seller=seller,
        name="Discovery warehouse",
        code="discovery",
        address_line_1="1 Discovery Road",
        city="Jaipur",
        state="Rajasthan",
        postal_code="302001",
        country_code="IN",
        is_default=True,
    )
    Inventory.objects.create(
        warehouse=warehouse,
        variant=first_variant,
        on_hand_quantity="10.000",
        reserved_quantity="2.000",
    )
    second_inventory = Inventory.objects.create(
        warehouse=warehouse,
        variant=second_variant,
    )
    return {
        "first": first,
        "second": second,
        "first_variant": first_variant,
        "second_variant": second_variant,
        "second_inventory": second_inventory,
    }


def result_ids(response):
    assert response.status_code == 200
    return [row["id"] for row in response.json()["data"]["results"]]


def test_category_brand_price_and_attribute_filters(discovery_catalogue):
    client = APIClient()
    first = str(discovery_catalogue["first"].id)
    second = str(discovery_catalogue["second"].id)

    assert set(result_ids(client.get("/api/v1/products/?category=clothing"))) == {
        first,
        second,
    }
    assert result_ids(client.get("/api/v1/products/?brand=alpha")) == [first]
    assert result_ids(client.get("/api/v1/products/?max_price=70")) == [second]
    assert result_ids(client.get("/api/v1/products/?min_price=70")) == [first]
    assert result_ids(client.get("/api/v1/products/?attr_discovery-colour=red")) == [
        first
    ]


def test_search_uses_configurable_synonyms_and_catalogue_typo_correction(
    discovery_catalogue,
):
    SearchSynonym.objects.create(phrase="jacket", alternatives=["coat"])
    client = APIClient()

    synonym_results = client.get("/api/v1/products/?search=jacket")
    typo_results = client.get("/api/v1/products/?search=Blu%20shrt")
    assistance = client.get("/api/v1/products/search-assistance/?q=jacket")
    typo_assistance = client.get("/api/v1/products/search-assistance/?q=Blu%20shrt")

    assert result_ids(synonym_results) == [str(discovery_catalogue["first"].id)]
    assert result_ids(typo_results) == [str(discovery_catalogue["second"].id)]
    assert assistance.json()["data"]["synonyms"] == ["coat"]
    assert assistance.json()["data"]["suggestions"] == ["Red coat"]
    assert typo_assistance.json()["data"]["corrected_query"] == "Blue shirt"


def test_search_assistance_reports_anonymous_thirty_day_trends(
    discovery_catalogue,
):
    client = APIClient()

    client.get("/api/v1/products/?search=coat")
    client.get("/api/v1/products/?search=coat")
    client.get("/api/v1/products/?search=shirt")
    response = client.get("/api/v1/products/search-assistance/")

    assert response.status_code == 200
    assert response.json()["data"]["trending"][:2] == [
        {"query": "coat", "searches": 2},
        {"query": "shirt", "searches": 1},
    ]
    assert SearchQueryEvent.objects.count() == 3


def test_stock_filter_and_minimum_price_ordering(discovery_catalogue):
    client = APIClient()
    first = str(discovery_catalogue["first"].id)
    second = str(discovery_catalogue["second"].id)

    assert result_ids(client.get("/api/v1/products/?in_stock=true")) == [first]
    assert result_ids(
        client.get("/api/v1/products/?in_stock=true&ordering=-created_at&page=1")
    ) == [first]
    assert result_ids(client.get("/api/v1/products/?in_stock=false")) == [second]
    assert result_ids(client.get("/api/v1/products/?ordering=minimum_price")) == [
        second,
        first,
    ]

    discovery_catalogue["second_inventory"].allow_backorder = True
    discovery_catalogue["second_inventory"].save(update_fields=("allow_backorder",))
    assert set(result_ids(client.get("/api/v1/products/?in_stock=true"))) == {
        first,
        second,
    }
    assert result_ids(client.get("/api/v1/products/?in_stock=false")) == []
    variant = discovery_catalogue["second_variant"]
    variant.is_active = False
    variant.save(update_fields=("is_active",))
    assert result_ids(client.get("/api/v1/products/?in_stock=true")) == [first]
    assert result_ids(client.get("/api/v1/products/?in_stock=false")) == [second]


def test_public_variant_reports_derived_stock(discovery_catalogue):
    response = APIClient().get(f"/api/v1/products/{discovery_catalogue['first'].id}/")

    assert response.status_code == 200
    variant = response.json()["data"]["variants"][0]
    assert Decimal(variant["available_quantity"]) == Decimal("8.000")
    assert variant["is_in_stock"] is True


def test_filter_metadata_is_derived_from_category_schema(discovery_catalogue):
    response = APIClient().get("/api/v1/products/filters/?category=clothing")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["category"] == "clothing"
    assert Decimal(data["minimum_price"]) == Decimal("50.00")
    assert Decimal(data["maximum_price"]) == Decimal("100.00")
    assert {brand["slug"] for brand in data["brands"]} == {"alpha", "beta"}
    assert data["attributes"][0]["code"] == "discovery-colour"
    assert {value["value"] for value in data["attributes"][0]["values"]} == {
        "red",
        "blue",
    }


def test_recommendation_placeholder_is_bounded_and_category_aware(
    discovery_catalogue,
):
    response = APIClient().get(
        "/api/v1/products/recommendations/?category=clothing&limit=1"
    )

    assert response.status_code == 200
    assert len(response.json()["data"]) == 1
    invalid = APIClient().get("/api/v1/products/recommendations/?limit=21")
    assert invalid.status_code == 400


def test_recommendations_reject_malformed_product_id_with_validation_error(
    discovery_catalogue,
):
    response = APIClient().get(
        "/api/v1/products/recommendations/?product=does-not-exist&limit=4"
    )

    assert response.status_code == 400
