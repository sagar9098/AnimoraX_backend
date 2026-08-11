import pytest
from django.urls import reverse

from apps.catalogue.models import (
    Attribute,
    AttributeValue,
    Brand,
    Category,
    CategoryAttribute,
    Unit,
)

pytestmark = pytest.mark.django_db


def test_category_tree_returns_active_nested_categories_in_sort_order(
    client,
    django_assert_num_queries,
):
    electronics = Category.objects.create(
        name="Electronics",
        slug="electronics",
        sort_order=20,
    )
    Category.objects.create(
        name="Fashion",
        slug="fashion",
        sort_order=10,
    )
    Category.objects.create(
        name="Mobiles",
        slug="mobiles",
        parent=electronics,
        sort_order=10,
    )
    hidden = Category.objects.create(
        name="Hidden",
        slug="hidden",
        is_active=False,
    )
    Category.objects.create(
        name="Hidden child",
        slug="hidden-child",
        parent=hidden,
    )

    with django_assert_num_queries(1):
        response = client.get(reverse("catalogue:category-tree"))

    assert response.status_code == 200
    categories = response.json()["data"]["categories"]
    assert [category["slug"] for category in categories] == [
        "fashion",
        "electronics",
    ]
    assert categories[1]["children"][0]["slug"] == "mobiles"
    assert "hidden-child" not in response.content.decode()


def test_category_schema_returns_flags_unit_and_active_values(client):
    category = Category.objects.create(name="Mobiles", slug="mobiles")
    unit = Unit.objects.create(
        name="Gigabyte",
        code="gb",
        symbol="GB",
        unit_type=Unit.UnitType.CUSTOM,
    )
    attribute = Attribute.objects.create(
        name="RAM",
        code="ram",
        data_type=Attribute.DataType.DROPDOWN,
    )
    AttributeValue.objects.create(
        attribute=attribute,
        value="8",
        label="8 GB",
        sort_order=10,
    )
    AttributeValue.objects.create(
        attribute=attribute,
        value="obsolete",
        is_active=False,
    )
    CategoryAttribute.objects.create(
        category=category,
        attribute=attribute,
        unit=unit,
        is_required=True,
        is_filterable=True,
        is_variant=True,
    )

    response = client.get(
        reverse("catalogue:category-schema", kwargs={"slug": "mobiles"})
    )

    assert response.status_code == 200
    assignment = response.json()["data"]["attributes"][0]
    assert assignment["attribute"]["code"] == "ram"
    assert assignment["attribute"]["values"] == [
        {
            "id": str(AttributeValue.objects.get(value="8").id),
            "value": "8",
            "label": "8 GB",
            "colour_code": "",
            "image_url": "",
            "sort_order": 10,
        }
    ]
    assert assignment["unit"]["code"] == "gb"
    assert assignment["is_required"]
    assert assignment["is_filterable"]
    assert assignment["is_variant"]
    assert "obsolete" not in response.content.decode()


def test_reference_list_is_paginated_and_excludes_inactive_rows(client):
    Brand.objects.create(name="Active Brand", slug="active-brand")
    Brand.objects.create(
        name="Hidden Brand",
        slug="hidden-brand",
        is_active=False,
    )

    response = client.get(reverse("catalogue:brand-list"))

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["data"]["count"] == 1
    assert body["data"]["results"][0]["slug"] == "active-brand"
    assert "hidden-brand" not in response.content.decode()


def test_inactive_or_unknown_category_schema_returns_not_found(client):
    Category.objects.create(
        name="Hidden",
        slug="hidden",
        is_active=False,
    )

    inactive_response = client.get(
        reverse("catalogue:category-schema", kwargs={"slug": "hidden"})
    )
    unknown_response = client.get(
        reverse("catalogue:category-schema", kwargs={"slug": "missing"})
    )

    assert inactive_response.status_code == 404
    assert unknown_response.status_code == 404
    assert inactive_response.json()["error"]["code"] == "not_found"
