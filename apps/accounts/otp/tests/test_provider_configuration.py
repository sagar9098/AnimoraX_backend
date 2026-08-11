import pytest
from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.accounts.otp.models import OTPProvider
from apps.accounts.otp.providers.custom_http import CustomHTTPOTPAdapter

pytestmark = pytest.mark.django_db


def test_provider_configuration_rejects_embedded_secret():
    provider = OTPProvider(
        name="Unsafe provider",
        code="unsafe",
        adapter_code="custom_http",
        configuration={
            "endpoint": "https://sms.example.com/send",
            "api_key": "must-not-be-stored-here",
        },
    )

    with pytest.raises(ValidationError):
        provider.full_clean()


@override_settings(DEBUG=False)
def test_custom_http_adapter_uses_environment_credential(monkeypatch):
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
        return {"message_id": "provider-message-1"}

    monkeypatch.setenv("TEST_SMS_CREDENTIAL", "credential-value")
    provider = OTPProvider(
        name="Custom HTTP",
        code="custom-http",
        adapter_code="custom_http",
        credential_env_var="TEST_SMS_CREDENTIAL",
        configuration={
            "endpoint": "https://sms.example.com/send",
            "timeout_seconds": 5,
        },
    )

    result = CustomHTTPOTPAdapter(transport=fake_transport).send_otp(
        provider,
        "+919876543210",
        "123456",
    )

    assert result.provider_reference == "provider-message-1"
    assert captured_request["headers"]["Authorization"] == ("Bearer credential-value")
    assert captured_request["payload"] == {
        "mobile_number": "+919876543210",
        "otp": "123456",
    }
