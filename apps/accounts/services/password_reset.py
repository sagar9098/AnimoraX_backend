from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import (
    BlacklistedToken,
    OutstandingToken,
)

from ..models import OTPRequest, User


class InvalidPasswordResetVerification(Exception):
    pass


@transaction.atomic
def reset_password_with_verified_otp(
    *,
    email,
    mobile_number,
    otp_request_id,
    new_password,
    **_validated_data,
):
    verification_cutoff = timezone.now() - timedelta(
        seconds=settings.OTP_PASSWORD_RESET_VERIFICATION_MAX_AGE_SECONDS
    )

    try:
        user = User.objects.select_for_update().get(
            email__iexact=email,
            mobile_number=mobile_number,
            is_active=True,
        )
        otp_request = OTPRequest.objects.select_for_update().get(
            id=otp_request_id,
            mobile_number=mobile_number,
            purpose=OTPRequest.Purpose.PASSWORD_RESET,
            status=OTPRequest.Status.VERIFIED,
            verified_at__gte=verification_cutoff,
            consumed_at__isnull=True,
        )
    except (User.DoesNotExist, OTPRequest.DoesNotExist) as error:
        raise InvalidPasswordResetVerification from error

    user.set_password(new_password)
    user.save(update_fields=("password",))
    otp_request.consumed_at = timezone.now()
    otp_request.save(update_fields=("consumed_at", "updated_at"))

    for outstanding_token in OutstandingToken.objects.filter(user=user):
        BlacklistedToken.objects.get_or_create(token=outstanding_token)

    return user
