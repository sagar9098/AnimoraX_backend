import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.marketplace.models import BusinessSettings


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["seller", "admin"])
@pytest.mark.parametrize("page_size", [500, 5000])
def test_report_pages_allow_ui_sizes_but_keep_public_api_limits(role, page_size):
    actor = User.objects.create_user(email=f"report-pagination-{role}@example.test")
    actor.groups.add(Group.objects.get(name=role))
    BusinessSettings.objects.update_or_create(pk=1, defaults={"report_row_limit": 250})
    client = APIClient()
    client.force_authenticate(actor)
    url = f"/api/v1/{role}/marketplace/reports/"
    response = client.get(url, {"kind": "stock", "page_size": page_size})
    assert response.status_code == 200, response.content
    assert response.data["data"]["page_size"] == 250
    assert client.get(url, {"page_size": 50001}).status_code == 400
    assert client.get("/api/v1/products/", {"page_size": page_size}).status_code == 400
