import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.test import override_settings

from apps.engagement.delivery import NotificationDeliveryError, deliver_notification

pytestmark = pytest.mark.django_db


@pytest.fixture
def message(monkeypatch):
    monkeypatch.setenv("TEST_WHATSAPP_TOKEN", "synthetic-token")
    return SimpleNamespace(
        channel="whatsapp",
        subject="Sale",
        body="New collection",
        user=SimpleNamespace(mobile_number="+91 9876543210"),
        template=SimpleNamespace(
            code="broadcast-test", preference_category="recommendations"
        ),
    )


@pytest.fixture(autouse=True)
def config():
    with override_settings(
        WHATSAPP_PROVIDER="meta",
        WHATSAPP_PHONE_NUMBER_ID="123456789",
        WHATSAPP_GRAPH_VERSION="v27.0",
        NOTIFICATION_WHATSAPP_TOKEN_ENV_VAR="TEST_WHATSAPP_TOKEN",
        WHATSAPP_TEMPLATES_JSON=json.dumps(
            {
                "recommendations": {
                    "name": "sale_notice",
                    "language": "en_US",
                    "body_fields": ["subject", "body"],
                }
            }
        ),
    ):
        yield


def test_meta_template_payload(message):
    transport = Mock(return_value={"messages": [{"id": "wamid.synthetic"}]})
    result = deliver_notification(message, transport=transport)
    url, payload, headers, timeout = transport.call_args.args
    assert url == "https://graph.facebook.com/v27.0/123456789/messages"
    assert payload["to"] == "919876543210"
    assert payload["type"] == "template"
    assert payload["template"]["components"][0]["parameters"] == [
        {"type": "text", "text": "Sale"},
        {"type": "text", "text": "New collection"},
    ]
    assert headers["Authorization"] == "Bearer synthetic-token"
    assert result.provider_reference == "wamid.synthetic"


@pytest.mark.parametrize("response", [{}, {"messages": []}, {"error": {"code": 100}}])
def test_meta_does_not_invent_success(message, response):
    with pytest.raises(NotificationDeliveryError, match="provider_rejected"):
        deliver_notification(message, transport=Mock(return_value=response))


def test_missing_token_never_sends(message, monkeypatch):
    monkeypatch.delenv("TEST_WHATSAPP_TOKEN")
    transport = Mock()
    with pytest.raises(NotificationDeliveryError, match="missing_credentials"):
        deliver_notification(message, transport=transport)
    transport.assert_not_called()


def test_invalid_phone_never_sends(message):
    message.user.mobile_number = "98765"
    transport = Mock()
    with pytest.raises(NotificationDeliveryError, match="invalid_recipient_phone"):
        deliver_notification(message, transport=transport)
    transport.assert_not_called()


def test_missing_template_never_sends(message):
    transport = Mock()
    with override_settings(WHATSAPP_TEMPLATES_JSON="{}"):
        with pytest.raises(
            NotificationDeliveryError, match="invalid_whatsapp_template_config"
        ):
            deliver_notification(message, transport=transport)
    transport.assert_not_called()
