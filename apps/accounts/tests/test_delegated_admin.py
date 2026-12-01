import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE

pytestmark = pytest.mark.django_db

ACCOUNTS = "/api/v1/admin/delegated-admins/"
PASSWORD = "/api/v1/auth/admin-password/"
PROFILE = "/api/v1/auth/profile/"
REFRESH = "/api/v1/auth/token/refresh/"


def signed_in(user):
    refresh = RefreshToken.for_user(user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {refresh.access_token}")
    return client, refresh


def test_delegated_admin_permissions_and_password_change():
    manager = User.objects.create_user(email="access-manager@example.test")
    manager.groups.add(Group.objects.get(name=ADMIN_ROLE))
    full, _ = signed_in(manager)
    password = "Banjo!Caliper-843"
    new_password = "Echo!Glacier-926"
    created = full.post(
        ACCOUNTS,
        {
            "email": "delegate@example.test",
            "password": password,
            "admin_scopes": ["orders"],
            "is_superuser": True,
        },
        format="json",
    )
    assert created.status_code == 400, created.data
    created = full.post(
        ACCOUNTS,
        {
            "email": "delegate@example.test",
            "password": password,
            "admin_scopes": ["orders"],
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    assert "password" not in created.data["data"]
    user = User.objects.get(pk=created.data["data"]["id"])
    assert not user.is_superuser and not user.is_staff
    delegated, refresh = signed_in(user)
    assert delegated.get(PROFILE).data["data"]["admin_scopes"] == ["orders"]
    orders = "/api/v1/admin/orders/"
    assert delegated.get(orders).status_code == 200
    assert delegated.get("/api/v1/admin/dashboard/").status_code == 403
    assert delegated.get(ACCOUNTS).status_code == 403
    assert delegated.patch("/api/v1/auth/admin-workspace/", {}).status_code == 403

    edited = full.patch(f"{ACCOUNTS}{user.pk}/", {"admin_scopes": []}, format="json")
    assert edited.status_code == 200
    assert delegated.get(orders).status_code == 403
    assert (
        delegated.post(
            PASSWORD,
            {"current_password": "wrong", "new_password": new_password},
            format="json",
        ).status_code
        == 400
    )
    assert (
        delegated.post(
            PASSWORD,
            {"current_password": password, "new_password": new_password},
            format="json",
        ).status_code
        == 200
    )
    assert delegated.get(PROFILE).status_code == 401
    guest = APIClient()
    assert (
        guest.post(REFRESH, {"refresh": str(refresh)}, format="json").status_code == 401
    )
    login = guest.post(
        "/api/v1/auth/login/",
        {"email": user.email, "password": new_password},
        format="json",
    )
    assert login.status_code == 200
