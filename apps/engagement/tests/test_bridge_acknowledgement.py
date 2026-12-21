from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.test import override_settings

from apps.engagement.delivery import NotificationDeliveryError, _http_delivery


@pytest.mark.parametrize(
    "response",
    [
        {},
        [],
        {"message_id": ""},
        {"message_id": "   "},
        {"message_id": "id-1", "success": False},
        {"message_id": "id-1", "error": "failed"},
    ],
)
@override_settings(
    NOTIFICATION_SMS_ENDPOINT="https://bridge.example/messages",
    NOTIFICATION_SMS_TOKEN_ENV_VAR="",
)
def test_bridge_does_not_invent_success(response):
    notification = SimpleNamespace(
        user=SimpleNamespace(mobile_number="+919876543210"),
        subject="Order",
        body="Packed",
        context={},
    )
    with pytest.raises(NotificationDeliveryError, match="provider_rejected"):
        _http_delivery(
            notification, channel="sms", transport=Mock(return_value=response)
        )


@override_settings(
    NOTIFICATION_SMS_ENDPOINT="https://bridge.example/messages",
    NOTIFICATION_SMS_TOKEN_ENV_VAR="",
)
def test_bridge_preserves_provider_acknowledgement():
    notification = SimpleNamespace(
        user=SimpleNamespace(mobile_number="+919876543210"),
        subject="Order",
        body="Packed",
        context={},
    )
    result = _http_delivery(
        notification,
        channel="sms",
        transport=Mock(return_value={"message_id": "sms-123"}),
    )
    assert result.provider_reference == "sms-123"
