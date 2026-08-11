import pytest
from django.test import override_settings
from django.urls import reverse

from apps.accounts.otp.models import OTPProvider, OTPRequest
from apps.accounts.otp.providers.base import (
    OTPProviderError,
    OTPSendResult,
    OTPVerifyResult,
)
from apps.accounts.otp.providers.registry import (
    register_adapter,
    unregister_adapter,
)

pytestmark = pytest.mark.django_db


class FailedPlatformAdapter:
    def send_otp(self, provider, mobile_number, otp_code):
        raise OTPProviderError("primary_unavailable")


class FakeProviderManagedAdapter:
    def __init__(self):
        self.sent_codes = []
        self.checked_codes = []

    def send_otp(self, provider, mobile_number, otp_code):
        self.sent_codes.append(otp_code)
        return OTPSendResult(provider_reference="VE-managed")

    def verify_otp(self, provider, mobile_number, otp_code):
        self.checked_codes.append(otp_code)
        return OTPVerifyResult(verified=otp_code == "654321")


@pytest.fixture
def managed_adapter():
    adapter = FakeProviderManagedAdapter()
    register_adapter("failed_platform", FailedPlatformAdapter)
    register_adapter("managed_test", lambda: adapter)
    yield adapter
    unregister_adapter("failed_platform")
    unregister_adapter("managed_test")


def create_fallback_providers():
    OTPProvider.objects.create(
        name="Primary",
        code="primary",
        adapter_code="failed_platform",
        is_default=True,
        priority=10,
    )
    return OTPProvider.objects.create(
        name="Provider managed fallback",
        code="managed-fallback",
        adapter_code="managed_test",
        verification_mode=OTPProvider.VerificationMode.PROVIDER,
        priority=20,
    )


def send_otp(client):
    return client.post(
        reverse("accounts:otp:send"),
        {
            "mobile_number": "+919876543210",
            "country_code": "IN",
            "purpose": OTPRequest.Purpose.PASSWORD_RESET,
        },
        content_type="application/json",
        REMOTE_ADDR="203.0.113.20",
    )


def verify_otp(client, request_id, code):
    return client.post(
        reverse("accounts:otp:verify"),
        {
            "request_id": request_id,
            "mobile_number": "+919876543210",
            "otp_code": code,
        },
        content_type="application/json",
    )


def test_provider_managed_fallback_stores_no_local_code_and_verifies(
    client,
    managed_adapter,
):
    fallback = create_fallback_providers()

    send_response = send_otp(client)
    request_id = send_response.json()["data"]["request_id"]
    otp_request = OTPRequest.objects.get(id=request_id)
    verify_response = verify_otp(client, request_id, "654321")

    assert send_response.status_code == 201
    assert otp_request.provider == fallback
    assert otp_request.code_hash == ""
    assert managed_adapter.sent_codes == [None]
    assert verify_response.status_code == 200
    otp_request.refresh_from_db()
    assert otp_request.status == OTPRequest.Status.VERIFIED
    assert otp_request.verification_attempts == 1
    assert managed_adapter.checked_codes == ["654321"]


@override_settings(OTP_MAX_VERIFICATION_ATTEMPTS=2)
def test_provider_managed_wrong_attempts_reach_terminal_failure(
    client,
    managed_adapter,
):
    create_fallback_providers()
    request_id = send_otp(client).json()["data"]["request_id"]

    first_response = verify_otp(client, request_id, "000000")
    second_response = verify_otp(client, request_id, "000000")

    assert first_response.status_code == 400
    assert second_response.status_code == 400
    otp_request = OTPRequest.objects.get(id=request_id)
    assert otp_request.status == OTPRequest.Status.FAILED
    assert otp_request.verification_attempts == 2


def test_provider_verification_error_returns_safe_failure(
    client,
    managed_adapter,
):
    create_fallback_providers()
    request_id = send_otp(client).json()["data"]["request_id"]

    def provider_error(*args, **kwargs):
        raise RuntimeError("provider detail must not escape")

    managed_adapter.verify_otp = provider_error
    response = verify_otp(client, request_id, "654321")

    assert response.status_code == 400
    assert "provider detail must not escape" not in response.content.decode()
    otp_request = OTPRequest.objects.get(id=request_id)
    assert otp_request.status == OTPRequest.Status.SENT
    assert otp_request.verification_attempts == 1
