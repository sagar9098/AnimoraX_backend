from unittest.mock import patch

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE, SUPPORT_AGENT_ROLE
from apps.common.media import can_access_media
from apps.common.models import MediaAsset
from apps.common.tests.factories import build_clean_media_asset
from apps.engagement.delivery import NotificationDeliveryError, process_notification
from apps.engagement.models import (
    ModerationStatus,
    Notification,
    NotificationAttempt,
    ProductReview,
    SellerReview,
    SupportMessage,
    SupportTicket,
)
from apps.orders.models import Order, OrderStatus, SellerOrder
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


@pytest.fixture
def engagement_setup():
    setup = build_order_setup()
    quote = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "cod"},
        format="json",
    )
    order_response = setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote.json()["data"]["id"],
            "idempotency_key": "phase12-order",
        },
        format="json",
    )
    order = Order.objects.get(pk=order_response.json()["data"]["id"])
    seller_order = SellerOrder.objects.order_by("created_at").first()
    order_item = seller_order.items.first()
    admin = User.objects.create_user(
        email="phase12-admin@example.com", password="Strong-test-password-123"
    )
    admin.groups.add(Group.objects.get(name=ADMIN_ROLE))
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    agent = User.objects.create_user(
        email="phase12-support@example.com", password="Strong-test-password-123"
    )
    agent.groups.add(Group.objects.get(name=SUPPORT_AGENT_ROLE))
    agent_client = APIClient()
    agent_client.force_authenticate(agent)
    review_asset = build_clean_media_asset(
        owner=setup["customer"],
        purpose=MediaAsset.Purpose.REVIEW_MEDIA,
    )
    support_asset = build_clean_media_asset(
        owner=setup["customer"],
        purpose=MediaAsset.Purpose.SUPPORT_ATTACHMENT,
        original_name="support.pdf",
        content_type="application/pdf",
    )
    return {
        **setup,
        "order": order,
        "seller_order": seller_order,
        "order_item": order_item,
        "admin": admin,
        "admin_client": admin_client,
        "agent": agent,
        "agent_client": agent_client,
        "review_asset": review_asset,
        "support_asset": support_asset,
    }


def mark_delivered(setup):
    setup["seller_order"].status = OrderStatus.DELIVERED
    setup["seller_order"].save(update_fields=("status", "updated_at"))
    setup["order"].status = OrderStatus.DELIVERED
    setup["order"].save(update_fields=("status", "updated_at"))


def test_only_delivered_customers_review_and_moderation_controls_publication(
    engagement_setup,
):
    payload = {
        "order_item": str(engagement_setup["order_item"].id),
        "rating": 5,
        "title": "Excellent",
        "body": "Verified delivered purchase.",
        "media": [str(engagement_setup["review_asset"].id)],
    }
    early = engagement_setup["client"].post(
        "/api/v1/engagement/mine/product-reviews/", payload, format="json"
    )
    assert early.status_code == 400
    mark_delivered(engagement_setup)
    created = engagement_setup["client"].post(
        "/api/v1/engagement/mine/product-reviews/", payload, format="json"
    )
    duplicate = engagement_setup["client"].post(
        "/api/v1/engagement/mine/product-reviews/", payload, format="json"
    )
    assert created.status_code == 201, created.json()
    assert duplicate.status_code == 400
    assert not can_access_media(AnonymousUser(), engagement_setup["review_asset"])
    review_id = created.json()["data"]["id"]
    assert (
        engagement_setup["client"]
        .get("/api/v1/engagement/product-reviews/")
        .json()["data"]["count"]
        == 0
    )
    approved = engagement_setup["admin_client"].post(
        f"/api/v1/admin/engagement/product-reviews/{review_id}/approve/",
        {},
        format="json",
    )
    assert approved.status_code == 200
    assert approved.json()["data"]["status"] == ModerationStatus.APPROVED
    assert can_access_media(AnonymousUser(), engagement_setup["review_asset"])
    public = engagement_setup["client"].get("/api/v1/engagement/product-reviews/")
    assert public.json()["data"]["count"] == 1
    assert ProductReview.objects.get().media.count() == 1
    assert created.json()["data"]["media"][0]["url"].endswith(
        f"/uploads/{engagement_setup['review_asset'].id}/download/"
    )


def test_delivered_customer_can_review_seller_once(engagement_setup):
    mark_delivered(engagement_setup)
    payload = {
        "seller_order": str(engagement_setup["seller_order"].id),
        "rating": 4,
        "body": "Good fulfilment.",
    }
    first = engagement_setup["client"].post(
        "/api/v1/engagement/mine/seller-reviews/", payload, format="json"
    )
    repeated = engagement_setup["client"].post(
        "/api/v1/engagement/mine/seller-reviews/", payload, format="json"
    )
    assert first.status_code == 201, first.json()
    assert repeated.status_code == 400
    assert SellerReview.objects.count() == 1


def test_templates_dispatch_all_channels_and_notifications_are_private(
    engagement_setup,
):
    engagement_setup["customer"].mobile_number = "+919876543210"
    engagement_setup["customer"].save(update_fields=("mobile_number",))
    for channel in ("in_app", "email", "sms", "push"):
        response = engagement_setup["admin_client"].post(
            "/api/v1/admin/engagement/notification-templates/",
            {
                "code": "order-update",
                "channel": channel,
                "subject_template": "Order {{ order_number }}",
                "body_template": "Hello {{ name }}",
            },
            format="json",
        )
        assert response.status_code == 201, response.json()
    dispatched = engagement_setup["admin_client"].post(
        "/api/v1/admin/engagement/notification-templates/dispatch/",
        {
            "user": str(engagement_setup["customer"].id),
            "template_code": "order-update",
            "context": {"order_number": "AX-1", "name": "Customer"},
        },
        format="json",
    )
    assert dispatched.status_code == 201, dispatched.json()
    assert len(dispatched.json()["data"]) == 4
    assert Notification.objects.count() == 4
    assert Notification.objects.filter(status=Notification.Status.SENT).count() == 1
    assert Notification.objects.filter(status=Notification.Status.PENDING).count() == 3
    assert NotificationAttempt.objects.count() == 1

    from apps.marketplace.models import IntegrationSettings, PushDevice, PushReceipt

    # Push follows the admin-enabled FCM v1 path, not the old generic HTTP bridge.
    config, _ = IntegrationSettings.objects.get_or_create(pk=1)
    config.push_enabled = True
    config.firebase_project_id = "qa-notification-test"
    config.save()
    device = PushDevice.objects.create(
        user=engagement_setup["customer"],
        token="synthetic-device-token-for-test",
        token_digest="a" * 64,
        label="Synthetic test device",
    )
    fcm_requests = []

    def fake_fcm(url, payload, headers):
        assert (
            url
            == "https://fcm.googleapis.com/v1/projects/qa-notification-test/messages:send"
        )
        assert headers == {"Authorization": "Bearer synthetic-fcm-access"}
        assert payload["message"]["token"] == device.token
        assert payload["message"]["notification"] == {
            "title": "Order AX-1",
            "body": "Hello Customer",
        }
        assert payload["message"]["data"]["notification_id"]
        fcm_requests.append(payload)
        return {"name": "projects/qa-notification-test/messages/test-1"}

    def fake_transport(url, payload, headers, timeout):
        assert url.startswith("https://")
        assert payload["recipient"]
        assert timeout == 10
        return {"message_id": f"provider-{payload['recipient']}"}

    def fake_email_sender(
        subject, body, sender, recipients, fail_silently, html_message=None
    ):
        assert recipients == [engagement_setup["customer"].email]
        assert fail_silently is False
        return 1

    with (
        override_settings(
            NOTIFICATION_SMS_ENDPOINT="https://sms.example.test/messages",
            NOTIFICATION_SMS_TOKEN_ENV_VAR="",
        ),
        patch(
            "apps.marketplace.push.access_token", return_value="synthetic-fcm-access"
        ),
        patch("apps.marketplace.push.request_json", side_effect=fake_fcm),
    ):
        for notification in Notification.objects.exclude(channel="in_app"):
            delivered = process_notification(
                notification.id,
                transport=fake_transport,
                email_sender=fake_email_sender,
            )
            assert delivered.status == Notification.Status.SENT
    assert NotificationAttempt.objects.count() == 4
    assert len(fcm_requests) == 1
    assert PushReceipt.objects.get(device=device).status == "sent"
    assert not Notification.objects.filter(provider_reference="").exists()
    listing = engagement_setup["client"].get("/api/v1/engagement/notifications/")
    notification_id = listing.json()["data"]["results"][0]["id"]
    read = engagement_setup["client"].post(
        f"/api/v1/engagement/notifications/{notification_id}/mark-read/",
        {},
        format="json",
    )
    assert read.status_code == 200
    assert read.json()["data"]["read_at"] is not None
    outsider = User.objects.create_user(
        email="phase12-outsider@example.com", password="Strong-test-password-123"
    )
    outsider.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    outsider_client = APIClient()
    outsider_client.force_authenticate(outsider)
    assert (
        outsider_client.get("/api/v1/engagement/notifications/").json()["data"]["count"]
        == 0
    )


@override_settings(
    NOTIFICATION_SMS_ENDPOINT="https://sms.example.test/messages",
    NOTIFICATION_SMS_TOKEN_ENV_VAR="",
)
def test_failed_notification_records_safe_error_and_can_retry(engagement_setup):
    engagement_setup["customer"].mobile_number = "+919876543210"
    engagement_setup["customer"].save(update_fields=("mobile_number",))
    template_response = engagement_setup["admin_client"].post(
        "/api/v1/admin/engagement/notification-templates/",
        {
            "code": "retryable-update",
            "channel": "sms",
            "subject_template": "Update",
            "body_template": "Delivery update",
        },
        format="json",
    )
    assert template_response.status_code == 201
    dispatched = engagement_setup["admin_client"].post(
        "/api/v1/admin/engagement/notification-templates/dispatch/",
        {
            "user": str(engagement_setup["customer"].id),
            "template_code": "retryable-update",
            "context": {},
        },
        format="json",
    )
    notification_id = dispatched.json()["data"][0]["id"]

    def unavailable_provider(*args):
        raise NotificationDeliveryError("network_error")

    failed = process_notification(notification_id, transport=unavailable_provider)
    assert failed.status == Notification.Status.FAILED
    assert failed.safe_error_code == "network_error"
    assert failed.attempts.count() == 1

    sent = process_notification(
        notification_id,
        transport=lambda *args: {"message_id": "sms-retry-1"},
    )
    assert sent.status == Notification.Status.SENT
    assert sent.provider_reference == "sms-retry-1"
    assert list(sent.attempts.values_list("status", flat=True)) == ["failed", "sent"]


def test_support_ticket_tracking_and_internal_notes_are_private(engagement_setup):
    created = engagement_setup["client"].post(
        "/api/v1/engagement/support/tickets/",
        {
            "subject": "Delivery question",
            "order": str(engagement_setup["order"].id),
            "message": "Please help.",
            "attachment": str(engagement_setup["support_asset"].id),
        },
        format="json",
    )
    assert created.status_code == 201, created.json()
    assert created.json()["data"]["messages"][0]["attachment_url"].endswith(
        f"/uploads/{engagement_setup['support_asset'].id}/download/"
    )
    ticket_id = created.json()["data"]["id"]
    internal = engagement_setup["agent_client"].post(
        f"/api/v1/admin/engagement/support-tickets/{ticket_id}/messages/",
        {"body": "Internal investigation.", "is_internal": True},
        format="json",
    )
    transitioned = engagement_setup["agent_client"].post(
        f"/api/v1/admin/engagement/support-tickets/{ticket_id}/transition/",
        {
            "status": "in_progress",
            "priority": "high",
            "assigned_to": str(engagement_setup["agent"].id),
            "note": "Investigating.",
        },
        format="json",
    )
    assert internal.status_code == 201, internal.json()
    assert transitioned.status_code == 200, transitioned.json()
    assert can_access_media(
        engagement_setup["agent"], engagement_setup["support_asset"]
    )
    customer_detail = engagement_setup["client"].get(
        f"/api/v1/engagement/support/tickets/{ticket_id}/"
    )
    customer_bodies = [
        message["body"] for message in customer_detail.json()["data"]["messages"]
    ]
    assert "Internal investigation." not in customer_bodies
    assert SupportMessage.objects.filter(is_internal=True).count() == 1
    ticket = SupportTicket.objects.get(pk=ticket_id)
    assert ticket.status == SupportTicket.Status.IN_PROGRESS
    assert ticket.priority == SupportTicket.Priority.HIGH
    assert ticket.status_history.count() == 2


def test_public_reviews_hide_reviewer_contact_details_and_filter_by_product(
    engagement_setup,
):
    mark_delivered(engagement_setup)
    item = engagement_setup["order_item"]
    created = engagement_setup["client"].post(
        "/api/v1/engagement/mine/product-reviews/",
        {"order_item": str(item.id), "rating": 4, "body": "Solid."},
        format="json",
    )
    seller_review = engagement_setup["client"].post(
        "/api/v1/engagement/mine/seller-reviews/",
        {"seller_order": str(engagement_setup["seller_order"].id), "rating": 5},
        format="json",
    )
    assert created.status_code == 201, created.json()
    assert seller_review.status_code == 201, seller_review.json()
    ProductReview.objects.update(status=ModerationStatus.APPROVED)
    SellerReview.objects.update(status=ModerationStatus.APPROVED)
    anonymous = APIClient()

    for path in (
        "/api/v1/engagement/product-reviews/",
        "/api/v1/engagement/seller-reviews/",
    ):
        response = anonymous.get(path)
        assert response.status_code == 200
        body = response.content.decode()
        assert engagement_setup["customer"].email not in body
        result = response.json()["data"]["results"][0]
        assert "customer_email" not in result
        assert "customer" not in result
        assert "moderation_note" not in result
        assert result["reviewer_name"]

    matching = anonymous.get(
        f"/api/v1/engagement/product-reviews/?product={item.product_id}"
    )
    other = anonymous.get(
        "/api/v1/engagement/product-reviews/"
        "?product=00000000-0000-0000-0000-000000000000"
    )
    malformed = anonymous.get("/api/v1/engagement/product-reviews/?product=nope")
    assert matching.json()["data"]["count"] == 1
    assert other.json()["data"]["count"] == 0
    assert malformed.status_code == 400
