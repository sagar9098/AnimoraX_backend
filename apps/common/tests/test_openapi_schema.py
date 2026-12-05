import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

pytestmark = pytest.mark.django_db


def test_openapi_schema_requires_admin_and_contains_health_check(client):
    assert client.get(reverse("api-schema")).status_code in (401, 403)
    user = get_user_model().objects.create_superuser(
        email="schema-audit@example.test", password="Schema-test-123!"
    )
    client.force_login(user)
    from rest_framework_simplejwt.tokens import AccessToken

    client.defaults["HTTP_AUTHORIZATION"] = f"Bearer {AccessToken.for_user(user)}"
    response = client.get(reverse("api-schema"))

    assert response.status_code == 200
    assert b"/api/v1/health/" in response.content
    assert b"/api/v1/auth/password-reset/" in response.content
    assert b"/api/v1/catalogue/categories/tree/" in response.content
    assert b"/api/v1/catalogue/categories/{slug}/schema/" in response.content
    assert b"/api/v1/admin/catalogue/categories/" in response.content
    assert b"/api/v1/admin/catalogue/audit-events/" in response.content
    assert b"/api/v1/products/" in response.content
    assert b"/api/v1/seller/products/" in response.content
    assert b"/api/v1/admin/products/" in response.content
