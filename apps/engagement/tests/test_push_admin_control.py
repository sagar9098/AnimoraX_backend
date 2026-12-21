from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.engagement.delivery import NotificationDeliveryError, deliver_notification
from apps.marketplace.models import IntegrationSettings

pytestmark = pytest.mark.django_db


def test_push_disabled_by_admin_never_calls_fcm_or_legacy_bridge():
    IntegrationSettings.objects.update_or_create(pk=1, defaults={"push_enabled": False})
    with (
        patch("apps.marketplace.push.deliver_push") as fcm,
        patch("apps.engagement.delivery._http_delivery") as bridge,
    ):
        with pytest.raises(NotificationDeliveryError, match="push_disabled_by_admin"):
            deliver_notification(SimpleNamespace(channel="push"))
    fcm.assert_not_called()
    bridge.assert_not_called()
