import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.storefront.models import StorefrontBranding

pytestmark = pytest.mark.django_db


def test_sakura_settings_permissions_and_public_roundtrip():
    public = APIClient()
    path = "/api/v1/admin/storefront/branding/"
    public_path = "/api/v1/storefront/branding/"
    assert public.get(public_path).data["data"]["sakura_rain_enabled"] is False
    assert public.patch(
        path, {"sakura_rain_enabled": True}, format="json"
    ).status_code in (401, 403)
    customer = User.objects.create_user(
        email="effects-customer@example.test", password="Effects-test-123!"
    )
    public.force_authenticate(customer)
    assert (
        public.patch(path, {"sakura_rain_enabled": True}, format="json").status_code
        == 403
    )
    admin = User.objects.create_superuser(
        email="effects-admin@example.test", password="Effects-test-123!"
    )
    client = APIClient()
    client.force_authenticate(admin)
    for enabled in (True, False):
        result = client.patch(path, {"sakura_rain_enabled": enabled}, format="json")
        assert result.status_code == 200, result.data
        assert StorefrontBranding.objects.get(pk=1).sakura_rain_enabled is enabled
        assert public.get(public_path).data["data"]["sakura_rain_enabled"] is enabled
