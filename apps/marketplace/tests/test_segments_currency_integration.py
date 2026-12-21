import json
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import User
from apps.engagement.delivery import process_notification
from apps.engagement.models import Notification, NotificationPreference
from apps.marketplace.currency_conversion import (
    ConversionAdminView,
    apply_rates,
    sync_rates,
)
from apps.marketplace.customer_segments import campaign_users
from apps.marketplace.models import (
    Broadcast,
    BroadcastDelivery,
    CurrencyConversionSettings,
    CurrencyRate,
    CustomerSegment,
)
from apps.marketplace.notifications import process_broadcasts

pytestmark = pytest.mark.django_db


def customer(email):
    user = User.objects.create_user(email=email, password="Synthetic-test-only-123!")
    user.groups.add(Group.objects.get_or_create(name="customer")[0])
    return user


def test_segments_target_once_and_optouts_survive_queueing():
    chosen = customer("segment1@example.test")
    other = customer("segment2@example.test")
    chosen.last_login = timezone.now() - timedelta(days=50)
    chosen.save()
    other.last_login = timezone.now()
    other.save()
    segment = CustomerSegment.objects.create(
        name="Inactive", filters={"inactive_days": 30}
    )
    # date_joined does not matter when a historical last_login is available.
    broadcast = Broadcast.objects.create(
        subject="Hello",
        body="Offer",
        audience="customers",
        channel="in_app",
        scheduled_at=timezone.now() - timedelta(minutes=1),
        preference_category="recommendations",
    )
    broadcast.segments.add(segment)
    assert list(campaign_users(broadcast).values_list("id", flat=True)) == [chosen.id]
    NotificationPreference.objects.create(
        user=chosen, channels={"in_app": {"recommendations": False}}
    )
    assert process_broadcasts() == 1
    assert process_broadcasts() == 0
    notification = BroadcastDelivery.objects.get(broadcast=broadcast).notification
    assert process_notification(notification.id).status == "skipped"
    assert not Notification.objects.filter(user=other).exists()


def test_paused_campaign_preserves_queued_notifications_for_resume():
    chosen = customer("paused-campaign@example.test")
    NotificationPreference.objects.create(
        user=chosen, channels={"in_app": {"recommendations": True}}
    )
    broadcast = Broadcast.objects.create(
        subject="Sale",
        body="Offer",
        audience="customers",
        channel="in_app",
        scheduled_at=timezone.now() - timedelta(minutes=1),
        preference_category="recommendations",
    )
    broadcast.recipient_ids = [str(chosen.id)]
    broadcast.save()
    process_broadcasts()
    notification = BroadcastDelivery.objects.get(broadcast=broadcast).notification
    broadcast.is_active = False
    broadcast.save()
    assert process_notification(notification.id).status == "pending"
    broadcast.is_active = True
    broadcast.save()
    assert process_notification(notification.id).status == "sent"


def test_import_preserves_visibility_and_failure_is_atomic():
    CurrencyRate.objects.create(
        base_currency="USD",
        code="EUR",
        name="Euro",
        symbol="€",
        rate=1,
        is_active=True,
        checkout_enabled=True,
    )
    apply_rates({"base": "USD", "rates": {"EUR": ".9", "GBP": ".8"}}, "USD")
    eur = CurrencyRate.objects.get(code="EUR")
    assert eur.is_active and eur.checkout_enabled
    assert not CurrencyRate.objects.get(code="GBP").is_active
    with pytest.raises(ValidationError):
        apply_rates({"base": "USD", "rates": {"EUR": ".5", "GBP": -1}}, "USD")
    eur.refresh_from_db()
    assert eur.rate == Decimal(".9")


def test_automatic_sync_two_hour_gate_and_failure_retention():
    settings = CurrencyConversionSettings.objects.create(
        pk=1, enabled=True, mode="free"
    )
    raw = json.dumps(
        [{"base": "USD", "quote": "EUR", "rate": 0.92, "date": "2026-12-16"}]
    ).encode()
    with (
        patch(
            "apps.marketplace.currency_conversion.get_store_currency",
            return_value="USD",
        ),
        patch(
            "apps.marketplace.currency_conversion.urlopen", return_value=BytesIO(raw)
        ) as request,
    ):
        assert sync_rates()["updated"] == 1
        assert sync_rates()["skipped"]
        assert request.call_count == 1
    CurrencyConversionSettings.objects.filter(pk=1).update(
        last_attempt_at=timezone.now() - timedelta(hours=3)
    )
    with patch(
        "apps.marketplace.currency_conversion.urlopen", side_effect=TimeoutError
    ):
        with pytest.raises(ValidationError):
            sync_rates()
    assert CurrencyRate.objects.get(code="EUR").rate == Decimal(".92")
    settings.refresh_from_db()
    assert settings.last_error


def test_nonadmin_cannot_change_conversion():
    user = customer("currencycustomer@example.test")
    request = APIRequestFactory().patch("/", {"enabled": False}, format="json")
    force_authenticate(request, user)
    assert ConversionAdminView.as_view()(request).status_code == 403


def test_multichannel_campaign_atomic_and_deduplicated():
    from apps.marketplace.api import BroadcastViewSet

    admin = User.objects.create_superuser(
        email="campaign-admin@example.test", password="Synthetic-test-only-123!"
    )
    request = APIRequestFactory().post(
        "/",
        {
            "subject": "Sale",
            "body": "New collection",
            "audience": "customers",
            "channels": ["push", "in_app", "push"],
            "scheduled_at": timezone.now().isoformat(),
            "preference_category": "recommendations",
        },
        format="json",
    )
    force_authenticate(request, admin)
    response = BroadcastViewSet.as_view({"post": "multi_channel"})(request)
    assert response.status_code == 201
    assert Broadcast.objects.count() == 2
    assert set(Broadcast.objects.values_list("channel", flat=True)) == {
        "push",
        "in_app",
    }


def test_segment_preview_denied_to_customer():
    from apps.marketplace.segment_api import SegmentViewSet

    user = customer("no-segments@example.test")
    request = APIRequestFactory().get("/")
    force_authenticate(request, user)
    assert SegmentViewSet.as_view({"get": "customers"})(request).status_code == 403


def test_disabled_conversion_does_not_call_provider():
    CurrencyConversionSettings.objects.create(pk=1, enabled=False, mode="free")
    with patch("apps.marketplace.currency_conversion.urlopen") as provider:
        assert sync_rates()["skipped"]
        provider.assert_not_called()
