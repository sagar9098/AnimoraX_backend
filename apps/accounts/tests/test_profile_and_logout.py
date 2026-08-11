import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.accounts.services.registration import create_token_pair

pytestmark = pytest.mark.django_db


def authenticated_user():
    user = get_user_model().objects.create_user(
        email="buyer@example.com",
        password="Strong-test-password-123",
        first_name="Asha",
        last_name="Patel",
    )
    return user, create_token_pair(user)


def authorization_header(access_token):
    return {"HTTP_AUTHORIZATION": f"Bearer {access_token}"}


def test_profile_requires_authentication(client):
    response = client.get(reverse("accounts:profile"))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_failed"


def test_customer_can_read_and_update_profile(client):
    _, tokens = authenticated_user()
    headers = authorization_header(tokens["access"])

    get_response = client.get(reverse("accounts:profile"), **headers)
    patch_response = client.patch(
        reverse("accounts:profile"),
        {
            "first_name": "Anika",
            "mobile_number": "+919999999999",
        },
        content_type="application/json",
        **headers,
    )

    assert get_response.status_code == 200
    assert get_response.json()["data"]["email"] == "buyer@example.com"
    assert patch_response.status_code == 200
    assert patch_response.json()["data"]["first_name"] == "Anika"
    assert patch_response.json()["data"]["mobile_number"] == "+919999999999"


def test_logout_blacklists_refresh_token(client):
    _, tokens = authenticated_user()
    headers = authorization_header(tokens["access"])

    logout_response = client.post(
        reverse("accounts:logout"),
        {"refresh": tokens["refresh"]},
        content_type="application/json",
        **headers,
    )
    refresh_response = client.post(
        reverse("accounts:token-refresh"),
        {"refresh": tokens["refresh"]},
        content_type="application/json",
    )

    assert logout_response.status_code == 200
    assert logout_response.json()["status"] == "success"
    assert refresh_response.status_code == 401
    assert refresh_response.json()["status"] == "error"
