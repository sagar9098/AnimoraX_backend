import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE
from apps.catalogue.models import (
    Attribute,
    Brand,
    CatalogueAuditEvent,
    Category,
    CategoryAttribute,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user():
    user = get_user_model().objects.create_user(
        email="admin@example.com",
        password="Strong-test-password-123",
    )
    user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    return user


@pytest.fixture
def customer_user():
    user = get_user_model().objects.create_user(
        email="customer@example.com",
        password="Strong-test-password-123",
    )
    user.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    return user


@pytest.fixture
def admin_client(admin_user):
    client = APIClient()
    client.force_authenticate(admin_user)
    return client


def test_catalogue_mutations_require_admin_role(customer_user):
    url = reverse("catalogue-admin:brand-list")
    payload = {"name": "Acme", "slug": "acme"}

    anonymous_response = APIClient().post(url, payload, format="json")
    customer_client = APIClient()
    customer_client.force_authenticate(customer_user)
    customer_response = customer_client.post(url, payload, format="json")

    assert anonymous_response.status_code == 401
    assert customer_response.status_code == 403
    assert Brand.objects.count() == 0


def test_admin_create_records_actor_ip_and_snapshot(admin_client, admin_user):
    response = admin_client.post(
        reverse("catalogue-admin:brand-list"),
        {"name": "Acme", "slug": "acme"},
        format="json",
        REMOTE_ADDR="203.0.113.40",
    )

    assert response.status_code == 201
    assert response.json()["status"] == "success"
    brand = Brand.objects.get()
    event = CatalogueAuditEvent.objects.get()
    assert event.actor == admin_user
    assert event.requested_ip == "203.0.113.40"
    assert event.action == CatalogueAuditEvent.Action.CREATE
    assert event.entity_type == "brand"
    assert event.entity_id == brand.id
    assert event.changes["after"]["name"] == "Acme"


def test_case_insensitive_duplicate_returns_validation_error(admin_client):
    url = reverse("catalogue-admin:brand-list")
    first_response = admin_client.post(
        url,
        {"name": "Acme", "slug": "acme"},
        format="json",
    )
    second_response = admin_client.post(
        url,
        {"name": "ACME", "slug": "ACME"},
        format="json",
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 400
    assert Brand.objects.count() == 1
    assert CatalogueAuditEvent.objects.count() == 1


def test_category_cycle_update_is_rejected_without_audit(admin_client):
    root = Category.objects.create(name="Root", slug="root")
    child = Category.objects.create(name="Child", slug="child", parent=root)

    response = admin_client.patch(
        reverse("catalogue-admin:category-detail", kwargs={"pk": root.id}),
        {"parent": str(child.id)},
        format="json",
    )

    assert response.status_code == 400
    root.refresh_from_db()
    assert root.parent is None
    assert CatalogueAuditEvent.objects.count() == 0


def test_update_records_only_changed_fields(admin_client):
    brand = Brand.objects.create(name="Acme", slug="acme")

    response = admin_client.patch(
        reverse("catalogue-admin:brand-detail", kwargs={"pk": brand.id}),
        {"name": "Acme Global"},
        format="json",
    )

    assert response.status_code == 200
    brand.refresh_from_db()
    assert brand.name == "Acme Global"
    event = CatalogueAuditEvent.objects.get()
    assert event.action == CatalogueAuditEvent.Action.UPDATE
    assert event.changes == {"name": {"before": "Acme", "after": "Acme Global"}}


def test_delete_soft_deactivates_reference_record(admin_client, client):
    brand = Brand.objects.create(name="Acme", slug="acme")

    response = admin_client.delete(
        reverse("catalogue-admin:brand-detail", kwargs={"pk": brand.id})
    )

    assert response.status_code == 204
    brand.refresh_from_db()
    assert not brand.is_active
    event = CatalogueAuditEvent.objects.get()
    assert event.action == CatalogueAuditEvent.Action.DEACTIVATE
    assert event.changes["is_active"] == {
        "before": True,
        "after": False,
    }
    assert client.get(reverse("catalogue:brand-list")).json()["data"]["count"] == 0


def test_delete_category_assignment_is_hard_delete_with_audit(admin_client):
    category = Category.objects.create(name="Mobiles", slug="mobiles")
    attribute = Attribute.objects.create(
        name="RAM",
        code="ram",
        data_type=Attribute.DataType.DROPDOWN,
    )
    assignment = CategoryAttribute.objects.create(
        category=category,
        attribute=attribute,
    )

    response = admin_client.delete(
        reverse(
            "catalogue-admin:category-attribute-detail",
            kwargs={"pk": assignment.id},
        )
    )

    assert response.status_code == 204
    assert not CategoryAttribute.objects.filter(id=assignment.id).exists()
    event = CatalogueAuditEvent.objects.get()
    assert event.action == CatalogueAuditEvent.Action.DELETE
    assert event.entity_id == assignment.id
    assert event.changes["before"]["attribute"] == str(attribute.id)


def test_admin_can_read_audit_history_but_customer_cannot(
    admin_client,
    admin_user,
    customer_user,
):
    brand = Brand.objects.create(name="Acme", slug="acme")
    CatalogueAuditEvent.objects.create(
        actor=admin_user,
        action=CatalogueAuditEvent.Action.CREATE,
        entity_type="brand",
        entity_id=brand.id,
        entity_label=str(brand),
        changes={"after": {"name": "Acme"}},
    )
    url = reverse("catalogue-admin:audit-event-list")

    admin_response = admin_client.get(url)
    customer_client = APIClient()
    customer_client.force_authenticate(customer_user)
    customer_response = customer_client.get(url)

    assert admin_response.status_code == 200
    assert admin_response.json()["data"]["count"] == 1
    assert admin_response.json()["data"]["results"][0]["actor_email"] == (
        "admin@example.com"
    )
    assert customer_response.status_code == 403
