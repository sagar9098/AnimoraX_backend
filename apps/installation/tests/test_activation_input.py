import uuid

import pytest

from apps.installation.views import ActivateSerializer


@pytest.mark.parametrize("platform,code,valid", [
    ("gumroad", "A1B2C3D4-E5F60718-9ABCDEF0-1234ABCD", True),
    ("gumroad", str(uuid.UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")), True),
    ("envato", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", True),
    ("envato", "A1B2C3D4-E5F60718-9ABCDEF0-1234ABCD", False),
    ("direct", "A1B2C3D4-E5F60718-9ABCDEF0-1234ABCD", False),
    ("gumroad", "invalid", False),
])
def test_activation_code_format_depends_on_platform(platform, code, valid):
    serializer = ActivateSerializer(data={
        "platform_code": platform, "purchase_code": code,
        "customer_email": "buyer@example.com", "domain": "example.com",
        "environment": "production",
    })
    assert serializer.is_valid() is valid


def test_enforcement_cache_cannot_outlive_expiry(monkeypatch):
    from datetime import timedelta
    from unittest.mock import Mock

    from django.utils import timezone

    from apps.installation import enforcement, services

    cache = Mock()
    cache.get.return_value = None
    monkeypatch.setattr(enforcement, "cache", cache)
    monkeypatch.setattr(enforcement, "enforcement_enabled", lambda: True)
    monkeypatch.setattr(services, "licence_status", lambda: {
        "status": "active", "is_activated": True,
        "expires_at": timezone.now() + timedelta(seconds=3),
    })
    assert enforcement.is_licensed()
    assert 0 < cache.set.call_args.args[2] <= 3
