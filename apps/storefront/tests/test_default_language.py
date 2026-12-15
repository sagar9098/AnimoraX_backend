import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User

pytestmark = pytest.mark.django_db


def test_default_must_be_enabled_and_public_response_exposes_it():
    user = User.objects.create_superuser(
        email="locale-default@example.test", password="Test-Password-123"
    )
    client = APIClient()
    client.force_authenticate(user)
    path = "/api/v1/admin/storefront/languages/"
    assert (
        client.patch(
            path,
            {"enabled_locales": ["en", "hi"], "default_locale": "hi"},
            format="json",
        ).status_code
        == 200
    )
    data = APIClient().get("/api/v1/storefront/languages/").data["data"]
    assert data["default_locale"] == "hi"
    assert (
        client.patch(
            path, {"enabled_locales": ["en"], "default_locale": "hi"}, format="json"
        ).status_code
        == 400
    )
    # Existing clients that omit the new default still work when disabling it.
    assert (
        client.patch(path, {"enabled_locales": ["en"]}, format="json").status_code
        == 200
    )
    assert (
        APIClient().get("/api/v1/storefront/languages/").data["data"]["default_locale"]
        == "en"
    )
