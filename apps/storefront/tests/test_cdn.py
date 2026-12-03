from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.storefront.models import StorefrontBranding

pytestmark = pytest.mark.django_db


def test_cdn_default_permissions_and_roundtrip():
    public = APIClient()
    path = "/api/v1/admin/storefront/branding/"
    assert public.patch(path, {"cdn_enabled": True}, format="json").status_code in (
        401,
        403,
    )
    admin = User.objects.create_superuser(
        email="cdn-admin@example.test", password="Cdn-admin-123!"
    )
    client = APIClient()
    client.force_authenticate(admin)
    assert client.get(path).data["data"]["cdn_enabled"] is False
    assert client.patch(path, {"cdn_enabled": True}, format="json").status_code == 400
    for url in [
        "https://127.0.0.1/assets",
        "https://user:secret@example.test",
        "http://example.test",
    ]:
        assert (
            client.patch(path, {"cdn_base_url": url}, format="json").status_code == 400
        )
    with patch(
        "apps.common.outbound.socket.getaddrinfo",
        return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
    ):
        result = client.patch(
            path,
            {"cdn_enabled": True, "cdn_base_url": "https://cdn.example.test/assets/"},
            format="json",
        )
    assert result.status_code == 200, result.data
    assert result.data["data"]["cdn_base_url"] == "https://cdn.example.test/assets"
    assert (
        public.get("/api/v1/storefront/branding/").data["data"]["cdn_enabled"] is True
    )
    result = client.patch(path, {"cdn_enabled": False}, format="json")
    assert result.status_code == 200
    assert StorefrontBranding.objects.get(pk=1).cdn_enabled is False
    assert result.data["data"]["cdn_base_url"] == "https://cdn.example.test/assets"
