import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.accounts.services.registration import create_token_pair

pytestmark = pytest.mark.django_db


def test_refresh_rotates_tokens_and_rejects_replay(client):
    user = get_user_model().objects.create_user(
        email="buyer@example.com",
        password="Strong-test-password-123",
    )
    original_tokens = create_token_pair(user)

    response = client.post(
        reverse("accounts:token-refresh"),
        {"refresh": original_tokens["refresh"]},
        content_type="application/json",
    )
    replay_response = client.post(
        reverse("accounts:token-refresh"),
        {"refresh": original_tokens["refresh"]},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert set(response.json()["data"]["tokens"]) == {"access", "refresh"}
    assert replay_response.status_code == 401
    assert replay_response.json()["status"] == "error"
