from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.otp.models import OTPRequest

pytestmark = pytest.mark.django_db


def create_request(*, expires_at, status=OTPRequest.Status.SENT, code_hash="hash"):
    return OTPRequest.objects.create(
        mobile_number="+919876543210",
        country_code="IN",
        purpose=OTPRequest.Purpose.REGISTRATION,
        status=status,
        expires_at=expires_at,
        code_hash=code_hash,
    )


def test_cleanup_expires_overdue_requests_and_erases_hash(capsys):
    expired_request = create_request(expires_at=timezone.now() - timedelta(seconds=1))
    fresh_request = create_request(expires_at=timezone.now() + timedelta(minutes=5))

    call_command("cleanup_expired_otps")

    expired_request.refresh_from_db()
    fresh_request.refresh_from_db()
    assert expired_request.status == OTPRequest.Status.EXPIRED
    assert expired_request.code_hash == ""
    assert fresh_request.status == OTPRequest.Status.SENT
    assert fresh_request.code_hash == "hash"
    assert "Expired 1 OTP request(s)." in capsys.readouterr().out
