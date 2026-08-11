import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE, SELLER_ROLE

pytestmark = pytest.mark.django_db


def authenticated_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def test_super_admin_can_list_users_and_replace_allowlisted_roles():
    super_admin = get_user_model().objects.create_superuser(
        email="owner@example.com",
        password="Strong-test-password-123",
    )
    target = get_user_model().objects.create_user(
        email="member@example.com",
        password="Strong-test-password-123",
    )
    target.groups.add(Group.objects.get(name=CUSTOMER_ROLE))

    client = authenticated_client(super_admin)
    response = client.get("/api/v1/admin/users/?search=member")

    assert response.status_code == 200
    assert response.data["data"]["results"][0]["email"] == target.email

    response = client.post(
        f"/api/v1/admin/users/{target.id}/set-roles/",
        {"roles": [SELLER_ROLE, ADMIN_ROLE, SELLER_ROLE]},
        format="json",
    )

    assert response.status_code == 200
    assert set(response.data["data"]["roles"]) == {SELLER_ROLE, ADMIN_ROLE}
    assert set(target.groups.values_list("name", flat=True)) == {
        SELLER_ROLE,
        ADMIN_ROLE,
    }


def test_admin_role_cannot_manage_user_roles():
    admin = get_user_model().objects.create_user(
        email="admin@example.com",
        password="Strong-test-password-123",
    )
    admin.groups.add(Group.objects.get(name=ADMIN_ROLE))
    target = get_user_model().objects.create_user(
        email="member@example.com",
        password="Strong-test-password-123",
    )

    response = authenticated_client(admin).post(
        f"/api/v1/admin/users/{target.id}/set-roles/",
        {"roles": [SELLER_ROLE]},
        format="json",
    )

    assert response.status_code == 403
    assert not target.groups.exists()


def test_super_admin_role_update_rejects_unknown_role_without_mutation():
    super_admin = get_user_model().objects.create_superuser(
        email="owner@example.com",
        password="Strong-test-password-123",
    )
    target = get_user_model().objects.create_user(
        email="member@example.com",
        password="Strong-test-password-123",
    )
    target.groups.add(Group.objects.get(name=CUSTOMER_ROLE))

    response = authenticated_client(super_admin).post(
        f"/api/v1/admin/users/{target.id}/set-roles/",
        {"roles": ["root"]},
        format="json",
    )

    assert response.status_code == 400
    assert list(target.groups.values_list("name", flat=True)) == [CUSTOMER_ROLE]
