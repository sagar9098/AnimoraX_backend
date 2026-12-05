from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.db import transaction
from django.utils import timezone

from apps.common.db_locks import row_lock_options

from ..models import OTPRequest
from ..providers.registry import get_adapter


class OTPVerificationFailed(Exception):
    pass


def _record_provider_verification_attempt(*, request_id, mobile_number):
    with transaction.atomic():
        try:
            otp_request = (
                OTPRequest.objects.select_for_update(**row_lock_options())
                .select_related("provider")
                .get(id=request_id, mobile_number=mobile_number)
            )
        except OTPRequest.DoesNotExist:
            return None

        now = timezone.now()
        request_is_expired = (
            otp_request.expires_at is not None and otp_request.expires_at <= now
        )
        if request_is_expired and otp_request.status == OTPRequest.Status.SENT:
            otp_request.status = OTPRequest.Status.EXPIRED
            otp_request.code_hash = ""
            otp_request.save(update_fields=("status", "code_hash", "updated_at"))
            return None

        request_can_be_verified = (
            otp_request.status == OTPRequest.Status.SENT
            and otp_request.expires_at is not None
            and otp_request.provider is not None
            and otp_request.provider.verification_mode
            == otp_request.provider.VerificationMode.PROVIDER
        )
        if not request_can_be_verified:
            return None

        otp_request.verification_attempts += 1
        otp_request.save(update_fields=("verification_attempts", "updated_at"))
        return otp_request


def _finish_provider_verification(*, otp_request, verified):
    with transaction.atomic():
        current_request = OTPRequest.objects.select_for_update().get(id=otp_request.id)
        if current_request.status != OTPRequest.Status.SENT:
            return None

        if verified:
            current_request.status = OTPRequest.Status.VERIFIED
            current_request.verified_at = timezone.now()
        elif (
            current_request.verification_attempts
            >= settings.OTP_MAX_VERIFICATION_ATTEMPTS
        ):
            current_request.status = OTPRequest.Status.FAILED

        current_request.save(update_fields=("status", "verified_at", "updated_at"))
        return current_request if verified else None


def verify_platform_otp(
    *,
    request_id,
    mobile_number,
    otp_code,
    adapter_resolver=get_adapter,
):
    verification_succeeded = False
    otp_request = None

    provider_request = _record_provider_verification_attempt(
        request_id=request_id,
        mobile_number=mobile_number,
    )
    if provider_request is not None:
        try:
            adapter = adapter_resolver(provider_request.provider.adapter_code)
            verification_succeeded = adapter.verify_otp(
                provider_request.provider,
                mobile_number,
                otp_code,
            ).verified
        except Exception:
            verification_succeeded = False

        otp_request = _finish_provider_verification(
            otp_request=provider_request,
            verified=verification_succeeded,
        )
        if otp_request is None:
            raise OTPVerificationFailed
        return otp_request

    with transaction.atomic():
        try:
            otp_request = OTPRequest.objects.select_for_update().get(
                id=request_id,
                mobile_number=mobile_number,
            )
        except OTPRequest.DoesNotExist:
            pass

        if otp_request is not None:
            now = timezone.now()
            request_is_expired = (
                otp_request.expires_at is not None and otp_request.expires_at <= now
            )
            request_can_be_verified = (
                otp_request.status == OTPRequest.Status.SENT
                and otp_request.expires_at is not None
                and not request_is_expired
            )

            if request_is_expired and otp_request.status == OTPRequest.Status.SENT:
                otp_request.status = OTPRequest.Status.EXPIRED
                otp_request.code_hash = ""
                otp_request.save(update_fields=("status", "code_hash", "updated_at"))
            elif request_can_be_verified:
                otp_request.verification_attempts += 1
                verification_succeeded = check_password(
                    otp_code,
                    otp_request.code_hash,
                )

                if verification_succeeded:
                    otp_request.status = OTPRequest.Status.VERIFIED
                    otp_request.verified_at = now
                    otp_request.code_hash = ""
                    otp_request.save(
                        update_fields=(
                            "verification_attempts",
                            "status",
                            "verified_at",
                            "code_hash",
                            "updated_at",
                        )
                    )
                else:
                    if (
                        otp_request.verification_attempts
                        >= settings.OTP_MAX_VERIFICATION_ATTEMPTS
                    ):
                        otp_request.status = OTPRequest.Status.FAILED
                        otp_request.code_hash = ""

                    otp_request.save(
                        update_fields=(
                            "verification_attempts",
                            "status",
                            "code_hash",
                            "updated_at",
                        )
                    )

    if not verification_succeeded:
        raise OTPVerificationFailed

    return otp_request
