from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import CUSTOMER_ROLE, SELLER_ROLE
from apps.catalogue.models import Category, Unit
from apps.inventory.models import Inventory, InventoryTransaction
from apps.products.models import Product, ProductVariant

pytestmark = pytest.mark.django_db


@pytest.fixture
def api_setup():
    seller = User.objects.create_user(
        email="api-inventory-seller@example.com",
        password="Strong-test-password-123",
    )
    seller.groups.add(Group.objects.get(name=SELLER_ROLE))
    category = Category.objects.create(name="API Inventory", slug="api-inventory")
    unit = Unit.objects.create(
        name="API piece",
        code="api-piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
    )
    product = Product.objects.create(
        seller=seller,
        category=category,
        base_unit=unit,
        name="API product",
        slug="api-product",
        description="API product",
    )
    variant = ProductVariant.objects.create(
        product=product,
        sku="API-INV-001",
        mrp="50.00",
        selling_price="45.00",
    )
    client = APIClient()
    client.force_authenticate(seller)
    return client, seller, variant


def warehouse_payload(code="main"):
    return {
        "name": "Main warehouse",
        "code": code,
        "address_line_1": "1 Test Road",
        "city": "Jaipur",
        "state": "Rajasthan",
        "postal_code": "302001",
        "country_code": "in",
    }


def test_seller_can_manage_warehouse_and_first_is_default(api_setup):
    client, seller, _ = api_setup

    response = client.post("/api/v1/seller/warehouses/", warehouse_payload())

    assert response.status_code == 201
    assert response.data["status"] == "success"
    assert response.data["data"]["seller"] == seller.id
    assert response.data["data"]["country_code"] == "IN"
    assert response.data["data"]["is_default"] is True


def test_selecting_new_default_warehouse_switches_atomically(api_setup):
    client, _, _ = api_setup
    first = client.post(
        "/api/v1/seller/warehouses/",
        warehouse_payload("first"),
    ).data["data"]
    second_payload = warehouse_payload("second")
    second_payload["is_default"] = True

    second_response = client.post(
        "/api/v1/seller/warehouses/",
        second_payload,
    )

    assert second_response.status_code == 201
    first_response = client.get(f"/api/v1/seller/warehouses/{first['id']}/")
    assert first_response.data["data"]["is_default"] is False
    assert second_response.data["data"]["is_default"] is True


def test_customer_cannot_access_seller_inventory_api(api_setup):
    client, _, _ = api_setup
    customer = User.objects.create_user(
        email="inventory-customer@example.com",
        password="Strong-test-password-123",
    )
    customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    client.force_authenticate(customer)

    response = client.get("/api/v1/seller/inventory/")

    assert response.status_code == 403


def test_adjust_reserve_release_and_history_endpoints(api_setup):
    client, _, variant = api_setup
    warehouse_response = client.post(
        "/api/v1/seller/warehouses/",
        warehouse_payload(),
    )
    warehouse_id = warehouse_response.data["data"]["id"]
    adjustment = client.post(
        "/api/v1/seller/inventory/adjust/",
        {
            "warehouse": warehouse_id,
            "variant": str(variant.id),
            "on_hand_delta": "8.000",
            "low_stock_threshold": "2.000",
            "idempotency_key": "api-opening-stock",
        },
    )

    assert adjustment.status_code == 200
    inventory_data = adjustment.data["data"]["inventory"]
    inventory_id = inventory_data["id"]
    assert inventory_data["available_quantity"] == "8.000"

    reservation = client.post(
        f"/api/v1/seller/inventory/{inventory_id}/reserve/",
        {
            "quantity": "6.000",
            "idempotency_key": "api-cart",
            "reference_type": "cart",
            "reference_id": "cart-100",
        },
    )
    assert reservation.status_code == 201
    reservation_id = reservation.data["data"]["id"]

    low_stock = client.get("/api/v1/seller/inventory/?low_stock=true")
    assert low_stock.status_code == 200
    assert low_stock.data["data"]["count"] == 1
    assert low_stock.data["data"]["results"][0]["is_low_stock"] is True

    released = client.post(
        f"/api/v1/seller/inventory-reservations/{reservation_id}/release/"
    )
    assert released.status_code == 200
    assert released.data["data"]["status"] == "released"

    inventory = Inventory.objects.get(pk=inventory_id)
    assert inventory.reserved_quantity == Decimal("0.000")
    history = client.get(
        f"/api/v1/seller/inventory-transactions/?inventory={inventory_id}"
    )
    assert history.status_code == 200
    assert history.data["data"]["count"] == 3
    assert InventoryTransaction.objects.count() == 3


def test_adjustment_rejects_cross_seller_ownership(api_setup):
    client, _, variant = api_setup
    other_seller = User.objects.create_user(
        email="warehouse-owner@example.com",
        password="Strong-test-password-123",
    )
    other_seller.groups.add(Group.objects.get(name=SELLER_ROLE))
    client.force_authenticate(other_seller)
    warehouse = client.post(
        "/api/v1/seller/warehouses/",
        warehouse_payload("other-main"),
    ).data["data"]

    response = client.post(
        "/api/v1/seller/inventory/adjust/",
        {
            "warehouse": warehouse["id"],
            "variant": str(variant.id),
            "on_hand_delta": "2.000",
        },
    )

    assert response.status_code == 403
    assert Inventory.objects.count() == 0


@pytest.mark.parametrize(
    "path",
    (
        "/api/v1/seller/inventory/?warehouse=not-a-uuid",
        "/api/v1/seller/inventory/?variant=not-a-uuid",
        "/api/v1/seller/inventory-transactions/?inventory=not-a-uuid",
    ),
)
def test_inventory_filters_reject_malformed_ids(api_setup, path):
    client, _, _ = api_setup

    response = client.get(path)

    assert response.status_code == 400
