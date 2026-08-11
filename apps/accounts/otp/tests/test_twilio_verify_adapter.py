import pytest

from apps.accounts.otp.models import OTPProvider
from apps.accounts.otp.providers.base import OTPProviderError
from apps.accounts.otp.providers.twilio_verify import (
    TWILIO_VERIFY_BASE_URL,
    TwilioVerifyOTPAdapter,
)

pytestmark = pytest.mark.django_db


def twilio_provider():
    return OTPProvider(
        name="Twilio Verify",
        code="twilio",
        adapter_code="twilio_verify",
        verification_mode=OTPProvider.VerificationMode.PROVIDER,
        credential_env_var="TWILIO_API_KEY_SECRET",
        configuration={
            "username_env_var": "TWILIO_API_KEY",
            "service_sid": "VA1234567890",
            "channel": "sms",
            "timeout_seconds": 8,
        },
    )


def test_twilio_verify_adapter_matches_send_and_check_contract(monkeypatch):
    captured_requests = []

    def fake_transport(url, payload, username, password, timeout):
        captured_requests.append(
            {
                "url": url,
                "payload": payload,
                "username": username,
                "password": password,
                "timeout": timeout,
            }
        )
        if url.endswith("/Verifications"):
            return {"sid": "VE123", "status": "pending"}
        return {"status": "approved"}

    monkeypatch.setenv("TWILIO_API_KEY", "SK123")
    monkeypatch.setenv("TWILIO_API_KEY_SECRET", "secret-value")
    adapter = TwilioVerifyOTPAdapter(transport=fake_transport)

    send_result = adapter.send_otp(
        twilio_provider(),
        "+919876543210",
    )
    verify_result = adapter.verify_otp(
        twilio_provider(),
        "+919876543210",
        "123456",
    )

    assert captured_requests == [
        {
            "url": f"{TWILIO_VERIFY_BASE_URL}/VA1234567890/Verifications",
            "payload": {"To": "+919876543210", "Channel": "sms"},
            "username": "SK123",
            "password": "secret-value",
            "timeout": 8,
        },
        {
            "url": f"{TWILIO_VERIFY_BASE_URL}/VA1234567890/VerificationCheck",
            "payload": {"To": "+919876543210", "Code": "123456"},
            "username": "SK123",
            "password": "secret-value",
            "timeout": 8,
        },
    ]
    assert send_result.provider_reference == "VE123"
    assert verify_result.verified


def test_twilio_verify_adapter_rejects_non_pending_send(monkeypatch):
    monkeypatch.setenv("TWILIO_API_KEY", "SK123")
    monkeypatch.setenv("TWILIO_API_KEY_SECRET", "secret-value")

    def rejected_transport(url, payload, username, password, timeout):
        return {"status": "failed", "message": "must not escape"}

    with pytest.raises(OTPProviderError) as error:
        TwilioVerifyOTPAdapter(transport=rejected_transport).send_otp(
            twilio_provider(),
            "+919876543210",
        )

    assert error.value.error_code == "twilio_rejected"


def test_twilio_verify_adapter_requires_environment_credentials(monkeypatch):
    monkeypatch.delenv("TWILIO_API_KEY", raising=False)
    monkeypatch.delenv("TWILIO_API_KEY_SECRET", raising=False)

    with pytest.raises(OTPProviderError) as error:
        TwilioVerifyOTPAdapter(transport=lambda *args: {}).send_otp(
            twilio_provider(),
            "+919876543210",
        )

    assert error.value.error_code == "missing_credentials"
