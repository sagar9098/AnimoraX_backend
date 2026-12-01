from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from ..models import OTPRequest, User
from ..roles import CUSTOMER_ROLE


class RegistrationConflict(Exception):
    pass


class InvalidRegistrationVerification(Exception):
    pass


@transaction.atomic
def register_customer(**validated_data):
    referral_code = validated_data.pop("referral_code", None)
    validated_data.pop("password_confirm", None)
    otp_request_id = validated_data.pop("otp_request_id")
    password = validated_data.pop("password")
    verification_cutoff = timezone.now() - timedelta(
        seconds=settings.OTP_REGISTRATION_VERIFICATION_MAX_AGE_SECONDS
    )

    try:
        otp_request = OTPRequest.objects.select_for_update().get(
            id=otp_request_id,
            mobile_number=validated_data["mobile_number"],
            purpose=OTPRequest.Purpose.REGISTRATION,
            status=OTPRequest.Status.VERIFIED,
            verified_at__gte=verification_cutoff,
            consumed_at__isnull=True,
        )
    except OTPRequest.DoesNotExist as error:
        raise InvalidRegistrationVerification from error

    try:
        user = User.objects.create_user(
            password=password,
            **validated_data,
        )
    except IntegrityError as error:
        raise RegistrationConflict from error
    customer_group, _ = Group.objects.get_or_create(name=CUSTOMER_ROLE)
    user.groups.add(customer_group)
    if referral_code:
        from apps.marketplace.referrals import attach_referral

        attach_referral(customer=user, referrer_id=referral_code)
    otp_request.consumed_at = timezone.now()
    otp_request.save(update_fields=("consumed_at", "updated_at"))
    return user


def create_token_pair(user):
    refresh = RefreshToken.for_user(user)
    return {
        "access": str(refresh.access_token),
        "refresh": str(refresh),
    }
