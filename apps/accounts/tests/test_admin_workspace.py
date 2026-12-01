import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.roles import ADMIN_ROLE

pytestmark = pytest.mark.django_db


def test_only_admin_can_change_or_read_workspace_slug():
    users = get_user_model().objects
    admin = users.create_user(email="workspace-admin@example.test")
    admin.groups.add(Group.objects.get(name=ADMIN_ROLE))
    member = users.create_user(email="workspace-member@example.test", is_staff=True)
    workspace = reverse("accounts:admin-workspace")
    profile = reverse("accounts:profile")
    client = APIClient()

    assert (
        client.patch(workspace, {"slug": "store-ops"}, format="json").status_code == 401
    )
    client.force_authenticate(admin)
    assert client.get(profile).data["data"]["admin_workspace_slug"] == ""
    assert (
        client.patch(workspace, {"slug": "store-ops"}, format="json").status_code == 200
    )
    assert client.get(profile).data["data"]["admin_workspace_slug"] == "store-ops"

    client.force_authenticate(member)
    assert client.patch(workspace, {"slug": "other"}, format="json").status_code == 403
    assert client.get(profile).data["data"]["admin_workspace_slug"] is None

    client.force_authenticate(admin)
    assert client.get(profile).data["data"]["admin_workspace_slug"] == "store-ops"
    assert client.patch(workspace, {"slug": ""}, format="json").status_code == 200
    assert client.get(profile).data["data"]["admin_workspace_slug"] == ""
