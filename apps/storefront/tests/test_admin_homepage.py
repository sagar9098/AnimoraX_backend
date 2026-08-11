import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE
from apps.storefront.models import HomepageSection

pytestmark = pytest.mark.django_db


def authenticated_user(email, role):
    user = User.objects.create_user(
        email=email,
        password="Strong-test-password-123",
    )
    user.groups.add(Group.objects.get(name=role))
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_admin_manages_homepage_sections_and_public_cache_updates():
    admin = authenticated_user("homepage-admin@example.com", ADMIN_ROLE)
    created = admin.post(
        "/api/v1/admin/storefront/homepage-sections/",
        {
            "section_type": HomepageSection.Type.PROMOTIONAL_STRIP,
            "title": "Weekend delivery",
            "subtitle": "Configured without a frontend deployment",
            "layout": "strip",
            "content_source": {},
            "configuration": {
                "items": [{"title": "Free delivery over the configured threshold"}]
            },
            "item_limit": 1,
            "sort_order": 5,
            "audience": HomepageSection.Audience.ALL,
            "platform": HomepageSection.Platform.WEB,
            "is_active": True,
        },
        format="json",
    )

    assert created.status_code == 201
    section_id = created.data["data"]["id"]
    public = APIClient().get("/api/v1/storefront/homepage-sections/?platform=web")
    assert any(row["id"] == section_id for row in public.data["data"])

    disabled = admin.patch(
        f"/api/v1/admin/storefront/homepage-sections/{section_id}/",
        {"is_active": False},
        format="json",
    )
    refreshed = APIClient().get("/api/v1/storefront/homepage-sections/?platform=web")
    assert disabled.status_code == 200
    assert all(row["id"] != section_id for row in refreshed.data["data"])


def test_customer_cannot_manage_homepage_sections():
    customer = authenticated_user("homepage-customer@example.com", CUSTOMER_ROLE)

    response = customer.get("/api/v1/admin/storefront/homepage-sections/")

    assert response.status_code == 403
