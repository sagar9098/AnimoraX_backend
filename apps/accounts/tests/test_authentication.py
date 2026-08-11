import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

pytestmark = pytest.mark.django_db


def test_user_is_created_with_normalized_email():
    user = get_user_model().objects.create_user(
        email="Buyer@EXAMPLE.COM",
        password="test-password-123",
    )

    assert user.email == "buyer@example.com"
    assert user.check_password("test-password-123")
    assert not user.is_staff


def test_token_endpoint_returns_access_and_refresh_tokens(client):
    get_user_model().objects.create_user(
        email="buyer@example.com",
        password="test-password-123",
    )

    response = client.post(
        reverse("accounts:token-obtain"),
        {
            "email": "buyer@example.com",
            "password": "test-password-123",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert set(body["data"]["tokens"]) == {"access", "refresh"}
