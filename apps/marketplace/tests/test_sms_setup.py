import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from django.core.cache import cache
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import User
from apps.engagement.delivery import NotificationDeliveryError, deliver_notification
from apps.engagement.models import SmsSettings
from apps.engagement.sms import sms_config, twilio_request
from apps.marketplace.currency_conversion import ConversionSerializer, sync_rates
from apps.marketplace.models import CurrencyConversionSettings
from apps.marketplace.sms_setup import SmsSetupView

pytestmark = pytest.mark.django_db
SID = "AC" + "a" * 32


@pytest.fixture
def admin():
    cache.clear()
    return User.objects.create_superuser(
        email="sms-admin@example.test", password="Synthetic-only-123!"
    )


def call(user, method="get", data=None):
    request = getattr(APIRequestFactory(), method)("/", data=data or {}, format="json")
    force_authenticate(request, user)
    return SmsSetupView.as_view()(request)


def saved(admin):
    response = call(
        admin,
        "patch",
        {
            "enabled": True,
            "account_sid": SID,
            "sender": "+14155552671",
            "access_token": "synthetic-secret",
        },
    )
    assert response.status_code == 200
    return response


def test_encrypted_sms_token_and_preservation(admin):
    response = saved(admin)
    assert "synthetic-secret" not in str(response.data)
    assert "access_token" not in response.data["data"]
    assert b"synthetic-secret" not in bytes(SmsSettings.objects.get().encrypted_token)
    call(admin, "patch", {"enabled": False})
    assert sms_config()[1] == "synthetic-secret"


def test_incomplete_settings_cannot_enable(admin):
    assert call(admin, "patch", {"enabled": True}).status_code == 400
    assert not SmsSettings.objects.exists()


def test_customer_denied(admin):
    customer = User.objects.create_user(
        email="sms-customer@example.test", password="Synthetic-only-123!"
    )
    assert call(customer).status_code == 403
    assert call(customer, "patch", {"enabled": True}).status_code == 403


def test_twilio_request_encoding_and_auth(admin):
    saved(admin)
    row, token = sms_config()
    with patch(
        "apps.engagement.sms.urlopen",
        return_value=BytesIO(json.dumps({"sid": "SMsynthetic"}).encode()),
    ) as transport:
        result = twilio_request(
            row,
            token,
            {"To": "+919876543210", "From": row.sender, "Body": "Hello & welcome"},
        )
    request = transport.call_args.args[0]
    assert (
        request.full_url
        == f"https://api.twilio.com/2010-04-01/Accounts/{SID}/Messages.json"
    )
    assert b"Body=Hello+%26+welcome" in request.data
    assert request.get_header("Authorization").startswith("Basic ")
    assert result["sid"] == "SMsynthetic"


def message():
    return SimpleNamespace(
        channel="sms",
        user=SimpleNamespace(mobile_number="+919876543210"),
        subject="Sale",
        body="Hello",
        context={},
    )


def test_sms_worker_uses_saved_provider_and_rejects_false_success(admin):
    saved(admin)
    with patch(
        "apps.engagement.sms.twilio_request",
        return_value={"sid": "SMsynthetic", "status": "queued"},
    ):
        assert deliver_notification(message()).provider_reference == "SMsynthetic"
    with patch(
        "apps.engagement.sms.twilio_request",
        return_value={"sid": "SMsynthetic", "status": "failed"},
    ):
        with pytest.raises(NotificationDeliveryError, match="provider_rejected"):
            deliver_notification(message())


def test_disabled_sms_never_calls_provider(admin):
    saved(admin)
    call(admin, "patch", {"enabled": False})
    with patch("apps.engagement.sms.twilio_request") as transport:
        with pytest.raises(NotificationDeliveryError, match="sms_disabled_by_admin"):
            deliver_notification(message())
    transport.assert_not_called()


def test_sms_test_requires_consent(admin):
    saved(admin)
    with patch("apps.marketplace.sms_setup.deliver_sms") as send:
        assert (
            call(
                admin,
                "post",
                {"action": "test", "phone": "+919876543210", "body": "Test"},
            ).status_code
            == 400
        )
    send.assert_not_called()


def test_bridge_uses_strict_response_id(admin):
    assert (
        call(
            admin,
            "patch",
            {
                "enabled": True,
                "provider": "bridge",
                "endpoint": "https://sms.example.com/send",
                "access_token": "synthetic",
            },
        ).status_code
        == 200
    )
    transport = Mock(return_value={"message_id": "bridge-123"})
    assert (
        deliver_notification(message(), transport=transport).provider_reference
        == "bridge-123"
    )
    with pytest.raises(NotificationDeliveryError, match="provider_rejected"):
        deliver_notification(message(), transport=Mock(return_value={}))


def test_currency_paid_token_saved_and_used_without_environment():
    row = CurrencyConversionSettings.objects.create(pk=1)
    form = ConversionSerializer(
        row,
        data={
            "mode": "paid",
            "provider_url": "https://rates.example.com/",
            "access_token": "synthetic-rates",
        },
        partial=True,
    )
    assert form.is_valid(), form.errors
    form.save()
    assert "synthetic-rates" not in str(form.data)
    assert form.data["token_configured"]
    with (
        patch(
            "apps.marketplace.currency_conversion.urlopen",
            return_value=BytesIO(b'{"base":"USD","rates":{"EUR":0.9}}'),
        ) as transport,
        patch(
            "apps.marketplace.currency_conversion.get_store_currency",
            return_value="USD",
        ),
    ):
        assert sync_rates()["updated"] == 1
    assert (
        transport.call_args.args[0].get_header("Authorization")
        == "Bearer synthetic-rates"
    )
