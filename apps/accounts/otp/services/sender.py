from datetime import timedelta
from time import perf_counter

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.utils import timezone

from ..models import OTPProviderAttempt, OTPRequest
from ..providers.base import OTPProviderError
from ..providers.registry import get_adapter
from .code_generator import generate_numeric_otp
from .provider_selector import select_otp_providers
from .rate_limits import enforce_otp_send_limits


class OTPDeliveryUnavailable(Exception):
    pass


def send_platform_otp(
    *,
    mobile_number,
    purpose,
    country_code,
    requested_ip,
    code_generator=generate_numeric_otp,
    adapter_resolver=get_adapter,
):
    enforce_otp_send_limits(mobile_number, requested_ip)
    providers = select_otp_providers(country_code)
    if not providers:
        raise OTPDeliveryUnavailable

    now = timezone.now()
    otp_code = code_generator(settings.OTP_LENGTH)
    otp_request = OTPRequest.objects.create(
        mobile_number=mobile_number,
        country_code=country_code.upper(),
        purpose=purpose,
        code_hash=make_password(otp_code),
        expires_at=now + timedelta(seconds=settings.OTP_EXPIRY_SECONDS),
        requested_ip=requested_ip,
    )

    for provider in providers:
        started_at = perf_counter()
        succeeded = False
        error_code = ""
        provider_reference = ""

        try:
            adapter = adapter_resolver(provider.adapter_code)
            provider_manages_code = (
                provider.verification_mode == provider.VerificationMode.PROVIDER
            )
            result = adapter.send_otp(
                provider,
                mobile_number,
                None if provider_manages_code else otp_code,
            )
            provider_reference = result.provider_reference
            succeeded = True
        except OTPProviderError as error:
            error_code = error.error_code
        except Exception:
            error_code = "provider_error"

        duration_ms = max(0, int((perf_counter() - started_at) * 1000))
        OTPProviderAttempt.objects.create(
            otp_request=otp_request,
            provider=provider,
            succeeded=succeeded,
            error_code=error_code,
            provider_reference=provider_reference,
            duration_ms=duration_ms,
        )

        if succeeded:
            otp_request.provider = provider
            otp_request.status = OTPRequest.Status.SENT
            update_fields = ["provider", "status", "updated_at"]
            if provider_manages_code:
                otp_request.code_hash = ""
                update_fields.append("code_hash")
            otp_request.save(update_fields=update_fields)
            return otp_request

    otp_request.status = OTPRequest.Status.FAILED
    otp_request.code_hash = ""
    otp_request.save(update_fields=("status", "code_hash", "updated_at"))
    raise OTPDeliveryUnavailable
