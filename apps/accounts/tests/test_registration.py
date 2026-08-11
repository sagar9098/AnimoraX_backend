from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from apps.accounts.otp.models import OTPRequest
from apps.accounts.roles import CUSTOMER_ROLE

pytestmark = pytest.mark.django_db


def create_verified_registration_otp(mobile_number="+919876543210"):
    return OTPRequest.objects.create(
        mobile_number=mobile_number,
        country_code="IN",
        purpose=OTPRequest.Purpose.REGISTRATION,
        status=OTPRequest.Status.VERIFIED,
        verified_at=timezone.now(),
    )


def registration_payload(**overrides):
    payload = {
        "email": "Buyer@Example.COM",
        "password": "Strong-test-password-123",
        "password_confirm": "Strong-test-password-123",
        "first_name": "Asha",
        "last_name": "Patel",
        "mobile_number": "+919876543210",
    }
    payload.update(overrides)
    if "otp_request_id" not in payload:
        otp_request = create_verified_registration_otp(payload["mobile_number"])
        payload["otp_request_id"] = str(otp_request.id)
    return payload


def test_customer_registration_creates_user_role_and_tokens(client):
    response = client.post(
        reverse("accounts:register"),
        registration_payload(),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "success"
    assert set(body["data"]["tokens"]) == {"access", "refresh"}
    assert body["data"]["user"]["roles"] == [CUSTOMER_ROLE]

    user = get_user_model().objects.get(email="buyer@example.com")
    assert user.groups.filter(name=CUSTOMER_ROLE).exists()
    assert user.check_password("Strong-test-password-123")
    otp_request = OTPRequest.objects.get(
        id=response.wsgi_request.POST.get("otp_request_id")
    )
    assert otp_request.consumed_at is not None


def test_registration_rejects_case_variant_duplicate_email(client):
    get_user_model().objects.create_user(
        email="buyer@example.com",
        password="Strong-test-password-123",
    )

    response = client.post(
        reverse("accounts:register"),
        registration_payload(email="BUYER@EXAMPLE.COM"),
    )

    assert response.status_code == 400
    assert response.json()["status"] == "error"
    assert get_user_model().objects.count() == 1


def test_registration_rejects_password_mismatch(client):
    response = client.post(
        reverse("accounts:register"),
        registration_payload(password_confirm="different-password"),
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"
    assert get_user_model().objects.count() == 0


def test_registration_rejects_invalid_mobile_number(client):
    response = client.post(
        reverse("accounts:register"),
        registration_payload(mobile_number="9876543210"),
    )

    assert response.status_code == 400
    assert "mobile_number" in response.json()["error"]["details"]
    assert get_user_model().objects.count() == 0


def test_registration_requires_verified_otp(client):
    otp_request = OTPRequest.objects.create(
        mobile_number="+919876543210",
        country_code="IN",
        purpose=OTPRequest.Purpose.REGISTRATION,
        status=OTPRequest.Status.SENT,
        verified_at=None,
    )

    response = client.post(
        reverse("accounts:register"),
        registration_payload(otp_request_id=str(otp_request.id)),
    )

    assert response.status_code == 400
    assert "otp_request_id" in response.json()["error"]["details"]
    assert get_user_model().objects.count() == 0


def test_registration_rejects_verified_otp_for_another_mobile(client):
    otp_request = create_verified_registration_otp("+919999999999")

    response = client.post(
        reverse("accounts:register"),
        registration_payload(otp_request_id=str(otp_request.id)),
    )

    assert response.status_code == 400
    assert get_user_model().objects.count() == 0


def test_consumed_registration_otp_cannot_be_reused(client):
    otp_request = create_verified_registration_otp()
    first_response = client.post(
        reverse("accounts:register"),
        registration_payload(otp_request_id=str(otp_request.id)),
    )
    get_user_model().objects.all().delete()
    second_response = client.post(
        reverse("accounts:register"),
        registration_payload(
            email="second@example.com",
            otp_request_id=str(otp_request.id),
        ),
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 400
    assert get_user_model().objects.count() == 0


def test_old_verified_otp_cannot_authorize_registration(client):
    otp_request = create_verified_registration_otp()
    otp_request.verified_at = timezone.now() - timedelta(minutes=11)
    otp_request.save(update_fields=("verified_at", "updated_at"))

    response = client.post(
        reverse("accounts:register"),
        registration_payload(otp_request_id=str(otp_request.id)),
    )

    assert response.status_code == 400
    assert get_user_model().objects.count() == 0
