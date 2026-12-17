from unittest.mock import patch

import pytest
from django.core.cache import cache
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import User
from apps.engagement.models import WhatsAppSettings
from apps.engagement.whatsapp import provider_config
from apps.marketplace.whatsapp_setup import WhatsAppSetupView

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    cache.clear()
    return User.objects.create_superuser(
        email="wa-admin@example.test", password="Synthetic-only-123!"
    )


def call(user, method="get", data=None):
    request = getattr(APIRequestFactory(), method)("/", data=data or {}, format="json")
    force_authenticate(request, user)
    return WhatsAppSetupView.as_view()(request)


def saved(admin):
    return call(
        admin,
        "patch",
        {
            "enabled": True,
            "phone_number_id": "123456789",
            "access_token": "synthetic-secret",
            "templates": {
                "recommendations": {
                    "name": "sale_notice",
                    "language": "en_US",
                    "body_fields": ["subject", "body"],
                }
            },
        },
    )


def test_token_encrypted_and_never_returned(admin):
    response = saved(admin)
    assert response.status_code == 200
    assert response.data["data"]["token_configured"] is True
    assert "synthetic-secret" not in str(response.data)
    assert "access_token" not in response.data["data"]
    assert b"synthetic-secret" not in bytes(
        WhatsAppSettings.objects.get().encrypted_token
    )
    assert provider_config()[1] == "synthetic-secret"
    assert call(admin, "patch", {"enabled": False}).status_code == 200
    assert provider_config()[1] == "synthetic-secret"


def test_incomplete_config_cannot_enable(admin):
    assert call(admin, "patch", {"enabled": True}).status_code == 400
    assert not WhatsAppSettings.objects.exists()


def test_customer_cannot_read_or_save(admin):
    customer = User.objects.create_user(
        email="wa-customer@example.test", password="Synthetic-only-123!"
    )
    assert call(customer).status_code == 403
    assert call(customer, "patch", {"enabled": False}).status_code == 403


def test_test_send_requires_consent(admin):
    saved(admin)
    with patch("apps.marketplace.whatsapp_setup.deliver_whatsapp") as send:
        response = call(
            admin,
            "post",
            {
                "action": "test",
                "phone": "+919876543210",
                "subject": "Sale",
                "body": "Test",
            },
        )
    assert response.status_code == 400
    send.assert_not_called()


def test_disabled_saved_settings_block_delivery(admin):
    from types import SimpleNamespace

    from apps.engagement.delivery import NotificationDeliveryError
    from apps.engagement.whatsapp import deliver_whatsapp

    saved(admin)
    call(admin, "patch", {"enabled": False})
    with pytest.raises(NotificationDeliveryError, match="whatsapp_disabled_by_admin"):
        deliver_whatsapp(
            SimpleNamespace(), transport=lambda *args: pytest.fail("Must not send")
        )


def test_invalid_template_rejected(admin):
    response = call(
        admin,
        "patch",
        {
            "templates": {
                "recommendations": {
                    "name": "INVALID",
                    "language": "en_US",
                    "body_fields": [],
                }
            }
        },
    )
    assert response.status_code == 400


def test_connection_verification_uses_saved_secret_and_rate_limits(admin):
    from io import BytesIO

    saved(admin)
    with patch(
        "apps.marketplace.whatsapp_setup.urlopen",
        return_value=BytesIO(b'{"id":"123456789","verified_name":"Test store"}'),
    ) as transport:
        response = call(admin, "post", {"action": "verify"})
        assert response.status_code == 200
        assert response.data["data"]["name"] == "Test store"
        assert (
            transport.call_args.args[0].get_header("Authorization")
            == "Bearer synthetic-secret"
        )
        assert "synthetic-secret" not in str(response.data)
        assert call(admin, "post", {"action": "verify"}).status_code == 429
        assert transport.call_count == 1


def test_test_message_returns_only_provider_acceptance(admin):
    from apps.engagement.delivery import NotificationDeliveryResult

    saved(admin)
    with patch(
        "apps.marketplace.whatsapp_setup.deliver_whatsapp",
        return_value=NotificationDeliveryResult("wamid.test"),
    ) as send:
        response = call(
            admin,
            "post",
            {
                "action": "test",
                "phone": "+919876543210",
                "subject": "Test",
                "body": "Hello",
                "consent": True,
            },
        )
    assert response.status_code == 200
    assert response.data["data"]["reference"] == "wamid.test"
    assert send.call_args.args[0].user.mobile_number == "+919876543210"
