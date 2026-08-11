import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE
from apps.inventory.models import Warehouse
from apps.shipping.models import (
    ShippingProvider,
    ShippingProviderAttempt,
    ShippingServiceArea,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def shipping_api_setup():
    seller = User.objects.create_user(
        email="shipping-api-seller@example.com",
        password="Strong-test-password-123",
    )
    warehouse = Warehouse.objects.create(
        seller=seller,
        name="API origin",
        code="api-origin",
        address_line_1="1 API Road",
        city="Jaipur",
        state="Rajasthan",
        postal_code="302001",
        country_code="IN",
        is_default=True,
    )
    provider = ShippingProvider.objects.create(
        name="Manual delivery",
        code="manual-delivery",
        adapter_code="manual",
        configuration={
            "base_rate": "10.00",
            "per_kg_rate": "5.00",
            "estimated_days": 2,
        },
        is_global_default=True,
        supports_cod=True,
    )
    ShippingServiceArea.objects.create(
        provider=provider,
        country_code="IN",
        state="rajasthan",
        city="udaipur",
        postal_code="313001",
        supports_cod=True,
        maximum_weight="5.000",
    )
    return warehouse, provider


def test_public_quote_uses_manual_rate_and_hides_configuration(shipping_api_setup):
    warehouse, provider = shipping_api_setup

    response = APIClient().post(
        "/api/v1/shipping/quote/",
        {
            "warehouse": str(warehouse.id),
            "destination": {
                "city": "Udaipur",
                "state": "Rajasthan",
                "postal_code": "313001",
                "country_code": "IN",
            },
            "weight": "2.000",
            "cod": True,
        },
        format="json",
    )

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["provider_code"] == provider.code
    assert data["rate"] == "20.00"
    assert data["estimated_days"] == 2
    assert "configuration" not in data
    assert ShippingProviderAttempt.objects.get().outcome == "selected"


def test_admin_configuration_rejects_embedded_secrets_and_customer(shipping_api_setup):
    admin_user = User.objects.create_user(
        email="shipping-admin@example.com",
        password="Strong-test-password-123",
    )
    admin_user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    customer = User.objects.create_user(
        email="shipping-customer@example.com",
        password="Strong-test-password-123",
    )
    customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    client = APIClient()
    client.force_authenticate(customer)
    denied = client.get("/api/v1/admin/shipping/providers/")

    client.force_authenticate(admin_user)
    rejected = client.post(
        "/api/v1/admin/shipping/providers/",
        {
            "name": "Unsafe",
            "code": "unsafe",
            "adapter_code": "custom_http",
            "configuration": {
                "rate_endpoint": "https://shipping.example.com/rate",
                "api_key": "embedded-secret",
            },
        },
        format="json",
    )

    assert denied.status_code == 403
    assert rejected.status_code == 400
    assert not ShippingProvider.objects.filter(code="unsafe").exists()


def test_admin_can_test_connection_and_read_attempt_log(shipping_api_setup):
    _, provider = shipping_api_setup
    admin_user = User.objects.create_user(
        email="shipping-health-admin@example.com",
        password="Strong-test-password-123",
    )
    admin_user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    client = APIClient()
    client.force_authenticate(admin_user)

    tested = client.post(
        f"/api/v1/admin/shipping/providers/{provider.id}/test-connection/"
    )
    attempts = client.get("/api/v1/admin/shipping/attempts/")

    assert tested.status_code == 200
    assert tested.json()["data"] == {"healthy": True, "error_code": ""}
    assert attempts.status_code == 200
    assert attempts.json()["data"]["count"] == 1
    assert attempts.json()["data"]["results"][0]["kind"] == "health"


def test_admin_can_atomically_replace_the_global_default(shipping_api_setup):
    _, original = shipping_api_setup
    replacement = ShippingProvider.objects.create(
        name="Replacement delivery",
        code="replacement-delivery",
        adapter_code="manual",
        configuration={"base_rate": "20.00", "estimated_days": 3},
    )
    admin_user = User.objects.create_user(
        email="shipping-default-admin@example.com",
        password="Strong-test-password-123",
    )
    admin_user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    client = APIClient()
    client.force_authenticate(admin_user)

    response = client.post(
        f"/api/v1/admin/shipping/providers/{replacement.id}/make-default/"
    )

    assert response.status_code == 200, response.json()
    original.refresh_from_db()
    replacement.refresh_from_db()
    assert not original.is_global_default
    assert replacement.is_global_default
    assert response.json()["data"]["is_global_default"] is True
