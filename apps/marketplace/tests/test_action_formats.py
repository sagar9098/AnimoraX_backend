"""Router integration: format suffixes must not turn custom actions into 500s."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import User
from apps.marketplace.models import Broadcast, CustomerSegment

pytestmark = pytest.mark.django_db


@pytest.fixture
def users():
    admin = User.objects.create_superuser(
        email="formats-admin@example.test", password="Synthetic-only-123!"
    )
    seller = User.objects.create_user(
        email="formats-seller@example.test", password="Synthetic-only-123!"
    )
    seller.groups.add(Group.objects.get_or_create(name="seller")[0])
    buyer = User.objects.create_user(
        email="formats-buyer@example.test", password="Synthetic-only-123!"
    )
    buyer.groups.add(Group.objects.get_or_create(name="customer")[0])
    return admin, seller, buyer


def call(user, path, method="get", data=None):
    request = getattr(APIRequestFactory(), method)(path, data=data or {}, format="json")
    force_authenticate(request, user)
    match = resolve(path)
    return match.func(request, **match.kwargs)


@pytest.mark.parametrize("suffix", ["/", ".json/"])
def test_customer_actions_accept_format_suffix_and_keep_permissions(users, suffix):
    admin, seller, buyer = users
    seller_path = "/api/v1/seller/marketplace/notification-campaigns/customers" + suffix
    segment_path = "/api/v1/admin/marketplace/segments/customers" + suffix
    assert call(seller, seller_path).status_code == 200
    assert call(admin, seller_path).status_code == 200
    assert call(buyer, seller_path).status_code == 403
    assert call(admin, segment_path).status_code == 200
    assert call(seller, segment_path).status_code == 403


@pytest.mark.parametrize("suffix", ["/", ".json/"])
def test_segment_preview_missing_object_returns_404_not_500(users, suffix):
    admin, _, _ = users
    prefix = "/api/v1/admin/marketplace/segments/"
    assert (
        call(
            admin, prefix + "00000000-0000-0000-0000-000000000000/preview" + suffix
        ).status_code
        == 404
    )
    segment = CustomerSegment.objects.create(name="Preview fixture", filters={})
    assert (
        call(admin, prefix + str(segment.pk) + "/preview" + suffix).status_code == 200
    )


def test_campaign_write_actions_accept_format_suffix(users):
    admin, seller, _ = users
    campaign = Broadcast.objects.create(
        seller=seller,
        approved=False,
        is_active=False,
        subject="Test",
        body="Test",
        channel="in_app",
        audience="customers",
        scheduled_at=timezone.now() + timedelta(days=1),
    )
    review = f"/api/v1/admin/marketplace/seller-notification-campaigns/{campaign.pk}"
    assert call(admin, review + "/approve.json/", "post").status_code == 200
    assert call(admin, review + "/pause.json/", "post").status_code == 200
    assert (
        call(
            seller,
            f"/api/v1/seller/marketplace/notification-campaigns/{campaign.pk}/pause.json/",
            "post",
        ).status_code
        == 200
    )
    assert (
        call(
            admin,
            "/api/v1/admin/marketplace/broadcasts/multi-channel.json/",
            "post",
            {
                "subject": "Test",
                "body": "Test",
                "audience": "customers",
                "channels": ["in_app", "email"],
                "scheduled_at": (timezone.now() + timedelta(days=1)).isoformat(),
                "preference_category": "recommendations",
            },
        ).status_code
        == 201
    )
