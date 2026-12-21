from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import User
from apps.engagement.delivery import (
    NotificationDeliveryError,
    process_pending_notifications,
)
from apps.engagement.models import Notification, NotificationTemplate
from apps.marketplace.campaign_delivery import reconcile_campaigns
from apps.marketplace.models import Broadcast
from apps.marketplace.notifications import process_broadcasts
from apps.marketplace.seller_campaigns import (
    SellerCampaignReviewViewSet,
    SellerCampaignSerializer,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def fixture():
    seller = User.objects.create_user(
        email="life-seller@example.test", password="Synthetic-only-123!"
    )
    seller.groups.add(Group.objects.get_or_create(name="seller")[0])
    customer = User.objects.create_user(
        email="life-buyer@example.test", password="Synthetic-only-123!"
    )
    customer.groups.add(Group.objects.get_or_create(name="customer")[0])
    admin = User.objects.create_superuser(
        email="life-admin@example.test", password="Synthetic-only-123!"
    )
    row = Broadcast.objects.create(
        seller=seller,
        approved=True,
        is_active=True,
        channel="in_app",
        audience="customers",
        preference_category="orders",
        subject="QA",
        body="QA",
        scheduled_at=timezone.now() - timedelta(minutes=1),
    )
    template = NotificationTemplate.objects.create(
        code="life", channel="in_app", body_template="QA", preference_category="orders"
    )
    return row, customer, admin, template


def admin_action(row, admin, action, data=None):
    request = APIRequestFactory().post("/", data or {}, format="json")
    force_authenticate(request, admin)
    return SellerCampaignReviewViewSet.as_view({"post": action})(request, pk=row.pk)


def test_paused_work_does_not_starve_unrelated_notifications_and_resumes(fixture):
    row, customer, admin, template = fixture
    row.started_at = timezone.now()
    row.is_active = False
    row.save()
    paused = Notification.objects.create(
        user=customer,
        template=template,
        channel="in_app",
        body="QA",
        context={"broadcast_id": str(row.pk)},
    )
    other = Notification.objects.create(
        user=customer, template=template, channel="in_app", body="Other"
    )
    processed = process_pending_notifications(limit=1)
    assert len(processed) == 1 and processed[0].pk == other.pk
    assert processed[0].status == "sent"
    assert admin_action(row, admin, "resume").status_code == 200
    assert process_pending_notifications()[0].pk == paused.pk
    paused.refresh_from_db()
    assert paused.status == "sent"


def test_completion_waits_for_delivery_and_failed_is_not_completed(fixture):
    row, customer, _, _ = fixture
    with patch(
        "apps.marketplace.customer_segments.campaign_users",
        return_value=User.objects.filter(pk=customer.pk),
    ):
        assert process_broadcasts() == 1
        process_broadcasts()
    row.refresh_from_db()
    assert row.queue_completed_at and not row.completed_at
    reconcile_campaigns()
    row.refresh_from_db()
    assert not row.completed_at
    process_pending_notifications()
    reconcile_campaigns()
    row.refresh_from_db()
    assert row.completed_at


def test_transient_retry_backoff_and_permanent_failure(fixture):
    row, customer, _, template = fixture
    n = Notification.objects.create(
        user=customer, template=template, channel="in_app", body="QA"
    )
    with patch(
        "apps.engagement.delivery.deliver_notification",
        side_effect=NotificationDeliveryError("network_error"),
    ):
        process_pending_notifications(retry_transient=True)
    n.refresh_from_db()
    assert n.status == "failed" and n.next_attempt_at > timezone.now()
    assert process_pending_notifications(retry_transient=True) == []
    Notification.objects.filter(pk=n.pk).update(
        next_attempt_at=timezone.now() - timedelta(seconds=1)
    )
    assert process_pending_notifications(retry_transient=True)[0].status == "sent"
    Notification.objects.filter(pk=n.pk).update(
        status="failed",
        safe_error_code="missing_credentials",
        next_attempt_at=timezone.now() - timedelta(seconds=1),
    )
    assert process_pending_notifications(retry_transient=True) == []


def test_rejection_requires_reason_and_editable_request_returns_to_review(fixture):
    row, _, admin, _ = fixture
    row.approved = False
    row.save()
    assert admin_action(row, admin, "reject", {"reason": "x"}).status_code == 400
    assert (
        admin_action(
            row, admin, "reject", {"reason": "Please revise content"}
        ).status_code
        == 200
    )
    row.refresh_from_db()
    assert row.rejection_reason and not row.is_active and not row.approved
    form = SellerCampaignSerializer(row, data={"body": "Revised"}, partial=True)
    assert form.is_valid(), form.errors


@pytest.mark.parametrize("channel,size", [("sms", 1601), ("whatsapp", 1025)])
def test_channel_limits_rejected_at_request_time(fixture, channel, size):
    row, _, _, _ = fixture
    row.approved = False
    row.save()
    form = SellerCampaignSerializer(
        row, data={"channel": channel, "body": "x" * size}, partial=True
    )
    assert not form.is_valid()


def test_counts_group_by_status_and_manual_retry_respects_attempt_limit(
    fixture, settings
):
    from apps.engagement.models import NotificationAttempt
    from apps.marketplace.campaign_delivery import delivery_counts, retry_campaign

    row, customer, _, template = fixture
    items = [
        Notification.objects.create(
            user=customer,
            template=template,
            channel="in_app",
            body="QA",
            status="failed",
            context={"broadcast_id": str(row.pk)},
        )
        for _ in range(2)
    ]
    for _ in range(settings.NOTIFICATION_MAX_ATTEMPTS):
        NotificationAttempt.objects.create(
            notification=items[0], status="failed", safe_error_code="network_error"
        )
    assert delivery_counts(row) == {"failed": 2}
    assert retry_campaign(row) == 1
    items[0].refresh_from_db()
    assert items[0].status == "failed"


def test_admin_and_seller_ownership_still_gate_resume_retry_and_reject(fixture):
    row, _, _, _ = fixture
    for action in ("resume", "retry", "reject"):
        assert (
            admin_action(
                row, row.seller, action, {"reason": "Not permitted"}
            ).status_code
            == 403
        )
