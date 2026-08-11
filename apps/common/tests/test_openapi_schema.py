from django.urls import reverse


def test_openapi_schema_is_public_and_contains_health_check(client):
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
