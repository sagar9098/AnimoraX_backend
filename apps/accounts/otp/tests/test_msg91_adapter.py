from urllib.parse import parse_qs, urlparse

import pytest
from django.test import override_settings

from apps.accounts.otp.models import OTPProvider
from apps.accounts.otp.providers.base import OTPProviderError
from apps.accounts.otp.providers.msg91 import (
    MSG91_SEND_OTP_ENDPOINT,
    MSG91OTPAdapter,
)

pytestmark = pytest.mark.django_db


def msg91_provider():
    return OTPProvider(
        name="MSG91",
        code="msg91",
        adapter_code="msg91",
        credential_env_var="MSG91_AUTH_KEY",
        configuration={
            "template_id": "template-123",
            "timeout_seconds": 7,
            "variables": {"brand": "AnimoraX"},
        },
    )


@override_settings(OTP_EXPIRY_SECONDS=300)
def test_msg91_adapter_matches_sendotp_contract(monkeypatch):
    captured_request = {}

    def fake_transport(url, payload, headers, timeout):
        captured_request.update(
            {
                "url": url,
                "payload": payload,
                "headers": headers,
                "timeout": timeout,
            }
        )
        return {
            "type": "success",
            "message": "provider-request-id",
        }

    monkeypatch.setenv("MSG91_AUTH_KEY", "auth-key-value")

    result = MSG91OTPAdapter(transport=fake_transport).send_otp(
        msg91_provider(),
        "+919876543210",
        "123456",
    )

    parsed_url = urlparse(captured_request["url"])
    query = parse_qs(parsed_url.query)
    assert f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}" == (
        MSG91_SEND_OTP_ENDPOINT
    )
    assert query["template_id"] == ["template-123"]
    assert query["mobile"] == ["919876543210"]
    assert query["authkey"] == ["auth-key-value"]
    assert query["otp"] == ["123456"]
    assert query["otp_expiry"] == ["5"]
    assert captured_request["payload"] == {"brand": "AnimoraX"}
    assert captured_request["timeout"] == 7
    assert result.provider_reference == "provider-request-id"


def test_msg91_adapter_rejects_provider_failure(monkeypatch):
    monkeypatch.setenv("MSG91_AUTH_KEY", "auth-key-value")

    def rejected_transport(url, payload, headers, timeout):
        return {
            "type": "error",
            "message": "provider detail must not escape",
        }

    with pytest.raises(OTPProviderError) as error:
        MSG91OTPAdapter(transport=rejected_transport).send_otp(
            msg91_provider(),
            "+919876543210",
            "123456",
        )

    assert error.value.error_code == "msg91_rejected"
