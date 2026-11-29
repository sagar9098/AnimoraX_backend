import pytest
from django.contrib.auth.hashers import check_password
from django.test import override_settings
from django.urls import reverse

from apps.accounts.otp.models import (
    OTPProvider,
    OTPProviderAttempt,
    OTPRequest,
)
from apps.accounts.otp.providers.base import (
    OTPProviderError,
    OTPSendResult,
)
from apps.accounts.otp.providers.registry import (
    register_adapter,
    unregister_adapter,
)

pytestmark = pytest.mark.django_db


class FakeOTPAdapter:
    def __init__(self, delivered_codes):
        self.delivered_codes = delivered_codes

    def send_otp(self, provider, mobile_number, otp_code):
        if provider.configuration.get("simulate_failure"):
            raise OTPProviderError("simulated_failure")

        self.delivered_codes[provider.code] = otp_code
        return OTPSendResult(provider_reference=f"message-{provider.code}")


@pytest.fixture
def delivered_codes():
    codes = {}
    adapter = FakeOTPAdapter(codes)
    register_adapter("test_adapter", lambda: adapter)
    yield codes
    unregister_adapter("test_adapter")


def create_provider(
    *,
    code="primary",
    is_default=True,
    priority=10,
    simulate_failure=False,
):
    return OTPProvider.objects.create(
        name=code.title(),
        code=code,
        adapter_code="test_adapter",
        is_default=is_default,
        priority=priority,
        configuration={"simulate_failure": simulate_failure},
    )


def send_payload(mobile_number="+919876543210"):
    return {
        "mobile_number": mobile_number,
        "country_code": "IN",
        "purpose": OTPRequest.Purpose.REGISTRATION,
    }


def send_otp(client, payload=None, requested_ip="203.0.113.10"):
    return client.post(
        reverse("accounts:otp:send"),
        payload or send_payload(),
        content_type="application/json",
        REMOTE_ADDR=requested_ip,
    )


def test_send_stores_hash_without_returning_otp(client, delivered_codes):
    create_provider()

    response = send_otp(client)

    assert response.status_code == 201
    otp_request = OTPRequest.objects.get()
    delivered_code = delivered_codes["primary"]
    assert otp_request.code_hash != delivered_code
    assert check_password(delivered_code, otp_request.code_hash)
    assert delivered_code not in response.content.decode()
    assert OTPProviderAttempt.objects.get().succeeded


def test_correct_otp_verifies_and_erases_hash(client, delivered_codes):
    create_provider()
    send_response = send_otp(client)
    request_id = send_response.json()["data"]["request_id"]

    response = client.post(
        reverse("accounts:otp:verify"),
        {
            "request_id": request_id,
            "mobile_number": "+919876543210",
            "otp_code": delivered_codes["primary"],
        },
        content_type="application/json",
    )

    assert response.status_code == 200
    otp_request = OTPRequest.objects.get(id=request_id)
    assert otp_request.status == OTPRequest.Status.VERIFIED
    assert otp_request.code_hash == ""
    assert otp_request.verified_at is not None


@override_settings(OTP_LENGTH=4)
def test_configured_otp_length_is_used_for_send_and_verify(
    client,
    delivered_codes,
):
    create_provider()
    request_id = send_otp(client).json()["data"]["request_id"]
    delivered_code = delivered_codes["primary"]

    response = client.post(
        reverse("accounts:otp:verify"),
        {
            "request_id": request_id,
            "mobile_number": "+919876543210",
            "otp_code": delivered_code,
        },
        content_type="application/json",
    )

    assert len(delivered_code) == 4
    assert response.status_code == 200


def test_provider_failure_falls_back_and_records_both_attempts(
    client,
    delivered_codes,
):
    primary = create_provider(simulate_failure=True)
    fallback = create_provider(
        code="fallback",
        is_default=False,
        priority=20,
    )

    response = send_otp(client)

    assert response.status_code == 201
    otp_request = OTPRequest.objects.get()
    assert otp_request.provider == fallback
    attempts = {
        attempt.provider_id: attempt for attempt in otp_request.provider_attempts.all()
    }
    assert attempts.keys() == {primary.pk, fallback.pk}
    assert attempts[primary.pk].error_code == "simulated_failure"
    assert attempts[fallback.pk].succeeded
    assert "fallback" in delivered_codes


def test_resend_delay_returns_rate_limit(client, delivered_codes):
    create_provider()
    first_response = send_otp(client)
    second_response = send_otp(client)

    assert first_response.status_code == 201
    assert second_response.status_code == 429
    assert second_response.json()["error"]["code"] == "rate_limited"
    assert OTPRequest.objects.count() == 1


@override_settings(
    OTP_RESEND_DELAY_SECONDS=0,
    OTP_SENDS_PER_IP_PER_HOUR=1,
)
def test_ip_hourly_limit_applies_across_mobile_numbers(client, delivered_codes):
    create_provider()
    first_response = send_otp(client)
    second_response = send_otp(
        client,
        payload=send_payload(mobile_number="+919999999999"),
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 429
    assert OTPRequest.objects.count() == 1


@override_settings(OTP_MAX_VERIFICATION_ATTEMPTS=2)
def test_attempt_limit_fails_request_and_erases_hash(client, delivered_codes):
    create_provider()
    request_id = send_otp(client).json()["data"]["request_id"]
    delivered_code = delivered_codes["primary"]
    wrong_code = "000000" if delivered_code != "000000" else "111111"
    payload = {
        "request_id": request_id,
        "mobile_number": "+919876543210",
        "otp_code": wrong_code,
    }

    first_response = client.post(
        reverse("accounts:otp:verify"),
        payload,
        content_type="application/json",
    )
    second_response = client.post(
        reverse("accounts:otp:verify"),
        payload,
        content_type="application/json",
    )

    assert first_response.status_code == 400
    assert second_response.status_code == 400
    otp_request = OTPRequest.objects.get(id=request_id)
    assert otp_request.verification_attempts == 2
    assert otp_request.status == OTPRequest.Status.FAILED
    assert otp_request.code_hash == ""
