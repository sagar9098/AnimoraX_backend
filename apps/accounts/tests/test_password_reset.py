from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from apps.accounts.otp.models import OTPRequest

pytestmark = pytest.mark.django_db

OLD_PASSWORD = "Old-strong-password-123"
NEW_PASSWORD = "New-strong-password-456"
MOBILE_NUMBER = "+919876543210"


def create_user():
    return get_user_model().objects.create_user(
        email="buyer@example.com",
        mobile_number=MOBILE_NUMBER,
        password=OLD_PASSWORD,
    )


def create_verified_reset_otp(**overrides):
    values = {
        "mobile_number": MOBILE_NUMBER,
        "country_code": "IN",
        "purpose": OTPRequest.Purpose.PASSWORD_RESET,
        "status": OTPRequest.Status.VERIFIED,
        "verified_at": timezone.now(),
    }
    values.update(overrides)
    return OTPRequest.objects.create(**values)


def reset_payload(otp_request, **overrides):
    payload = {
        "email": "buyer@example.com",
        "mobile_number": MOBILE_NUMBER,
        "otp_request_id": str(otp_request.id),
        "new_password": NEW_PASSWORD,
        "new_password_confirm": NEW_PASSWORD,
    }
    payload.update(overrides)
    return payload


def login(client, password=OLD_PASSWORD):
    return client.post(
        reverse("accounts:token-obtain"),
        {"email": "buyer@example.com", "password": password},
    )


def test_verified_otp_resets_password_consumes_otp_and_revokes_sessions(client):
    user = create_user()
    otp_request = create_verified_reset_otp()
    tokens = login(client).json()["data"]["tokens"]

    response = client.post(
        reverse("accounts:password-reset"),
        reset_payload(otp_request),
    )

    assert response.status_code == 200
    user.refresh_from_db()
    otp_request.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)
    assert otp_request.consumed_at is not None
    assert login(client).status_code == 401
    assert login(client, NEW_PASSWORD).status_code == 200
    assert (
        client.post(
            reverse("accounts:token-refresh"),
            {"refresh": tokens["refresh"]},
        ).status_code
        == 401
    )
    assert (
        client.get(
            reverse("accounts:profile"),
            HTTP_AUTHORIZATION=f"Bearer {tokens['access']}",
        ).status_code
        == 401
    )


def test_consumed_password_reset_otp_cannot_be_reused(client):
    create_user()
    otp_request = create_verified_reset_otp()

    first_response = client.post(
        reverse("accounts:password-reset"),
        reset_payload(otp_request),
    )
    second_response = client.post(
        reverse("accounts:password-reset"),
        reset_payload(
            otp_request,
            new_password="Another-strong-password-789",
            new_password_confirm="Another-strong-password-789",
        ),
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 400


def test_password_reset_rejects_account_or_mobile_mismatch(client):
    create_user()
    otp_request = create_verified_reset_otp()

    response = client.post(
        reverse("accounts:password-reset"),
        reset_payload(otp_request, email="another@example.com"),
    )

    assert response.status_code == 400
    assert "otp_request_id" in response.json()["error"]["details"]


def test_password_reset_rejects_stale_or_wrong_purpose_otp(client):
    user = create_user()
    stale_otp = create_verified_reset_otp(
        verified_at=timezone.now() - timedelta(minutes=11)
    )
    registration_otp = create_verified_reset_otp(
        purpose=OTPRequest.Purpose.REGISTRATION
    )

    stale_response = client.post(
        reverse("accounts:password-reset"),
        reset_payload(stale_otp),
    )
    purpose_response = client.post(
        reverse("accounts:password-reset"),
        reset_payload(registration_otp),
    )

    assert stale_response.status_code == 400
    assert purpose_response.status_code == 400
    user.refresh_from_db()
    assert user.check_password(OLD_PASSWORD)
