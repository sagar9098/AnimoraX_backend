import pytest
from rest_framework.test import APIClient

from apps.payments.models import PaymentProvider

pytestmark = pytest.mark.django_db


def test_public_configuration_returns_disabled_without_default_provider():
    response = APIClient().get("/api/v1/payments/configuration/")

    assert response.status_code == 200
    assert response.json() == {
        "status": "success",
        "data": {"enabled": False, "provider": None, "providers": []},
    }


def test_public_configuration_exposes_only_razorpay_public_key(monkeypatch):
    monkeypatch.setenv("TEST_RAZORPAY_KEY_ID", "rzp_test_public")
    monkeypatch.setenv("TEST_RAZORPAY_SECRET", "never-return-this")
    monkeypatch.setenv("TEST_RAZORPAY_WEBHOOK", "never-return-this-either")
    PaymentProvider.objects.create(
        name="Razorpay Checkout",
        code="razorpay",
        adapter_code=PaymentProvider.Adapter.RAZORPAY,
        key_id_env_var="TEST_RAZORPAY_KEY_ID",
        key_secret_env_var="TEST_RAZORPAY_SECRET",
        webhook_secret_env_var="TEST_RAZORPAY_WEBHOOK",
        configuration={"base_url": "https://api.razorpay.com"},
        is_default=True,
    )

    response = APIClient().get("/api/v1/payments/configuration/")

    assert response.status_code == 200
    provider = {
        "code": "razorpay",
        "name": "Razorpay Checkout",
        "adapter_code": "razorpay",
        "public_key": "rzp_test_public",
        "supported_countries": [],
        "supported_currencies": [],
        "is_default": True,
        "enabled": True,
    }
    assert response.json()["data"] == {
        "enabled": True,
        "provider": provider,
        "providers": [provider],
    }
    serialized = str(response.json())
    assert "TEST_RAZORPAY" not in serialized
    assert "never-return" not in serialized
    assert "configuration" not in serialized


def test_missing_public_key_disables_misconfigured_razorpay(monkeypatch):
    monkeypatch.delenv("MISSING_RAZORPAY_KEY_ID", raising=False)
    PaymentProvider.objects.create(
        name="Unavailable Razorpay",
        code="razorpay",
        adapter_code=PaymentProvider.Adapter.RAZORPAY,
        key_id_env_var="MISSING_RAZORPAY_KEY_ID",
        key_secret_env_var="MISSING_RAZORPAY_SECRET",
        webhook_secret_env_var="MISSING_RAZORPAY_WEBHOOK",
        is_default=True,
    )

    response = APIClient().get("/api/v1/payments/configuration/")

    assert response.status_code == 200
    assert response.json()["data"]["enabled"] is False
    assert response.json()["data"]["provider"]["public_key"] == ""
    assert response.json()["data"]["provider"]["enabled"] is False


def test_public_configuration_lists_country_and_currency_scoped_gateways(
    monkeypatch,
):
    for name in (
        "TEST_STRIPE_SECRET",
        "TEST_STRIPE_WEBHOOK",
        "TEST_PHONEPE_CLIENT",
        "TEST_PHONEPE_SECRET",
        "TEST_PHONEPE_WEBHOOK",
    ):
        monkeypatch.setenv(name, f"value-for-{name.lower()}")
    PaymentProvider.objects.create(
        name="Stripe",
        code="stripe",
        adapter_code=PaymentProvider.Adapter.STRIPE,
        key_secret_env_var="TEST_STRIPE_SECRET",
        webhook_secret_env_var="TEST_STRIPE_WEBHOOK",
        configuration={
            "return_url": "https://shop.example.com/orders/{order_id}",
            "supported_countries": ["US", "GB"],
            "supported_currencies": ["USD", "GBP"],
        },
        is_default=True,
    )
    PaymentProvider.objects.create(
        name="PhonePe",
        code="phonepe",
        adapter_code=PaymentProvider.Adapter.PHONEPE,
        key_id_env_var="TEST_PHONEPE_CLIENT",
        key_secret_env_var="TEST_PHONEPE_SECRET",
        webhook_secret_env_var="TEST_PHONEPE_WEBHOOK",
        configuration={
            "return_url": "https://shop.example.com/orders/{order_id}",
        },
    )

    data = APIClient().get("/api/v1/payments/configuration/").json()["data"]

    assert data["enabled"] is True
    assert [provider["code"] for provider in data["providers"]] == [
        "stripe",
        "phonepe",
    ]
    assert data["providers"][0]["supported_countries"] == ["US", "GB"]
    assert data["providers"][1]["supported_countries"] == ["IN"]
    assert data["providers"][1]["supported_currencies"] == ["INR"]
    assert "value-for-" not in str(data)
