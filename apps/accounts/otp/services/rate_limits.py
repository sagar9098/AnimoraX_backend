from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from ..models import OTPRequest


class OTPRateLimitExceeded(Exception):
    def __init__(self, retry_after_seconds):
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__("OTP request rate limit exceeded.")


def enforce_otp_send_limits(mobile_number, requested_ip):
    now = timezone.now()
    resend_delay = settings.OTP_RESEND_DELAY_SECONDS
    recent_sent_request = (
        OTPRequest.objects.filter(
            mobile_number=mobile_number,
            status__in=(
                OTPRequest.Status.SENT,
                OTPRequest.Status.VERIFIED,
            ),
            created_at__gte=now - timedelta(seconds=resend_delay),
        )
        .order_by("-created_at")
        .first()
    )

    if recent_sent_request:
        elapsed = (now - recent_sent_request.created_at).total_seconds()
        raise OTPRateLimitExceeded(resend_delay - elapsed)

    hour_start = now - timedelta(hours=1)
    number_request_count = OTPRequest.objects.filter(
        mobile_number=mobile_number,
        created_at__gte=hour_start,
    ).count()
    if number_request_count >= settings.OTP_SENDS_PER_NUMBER_PER_HOUR:
        raise OTPRateLimitExceeded(3600)

    if not requested_ip:
        return

    ip_request_count = OTPRequest.objects.filter(
        requested_ip=requested_ip,
        created_at__gte=hour_start,
    ).count()
    if ip_request_count >= settings.OTP_SENDS_PER_IP_PER_HOUR:
        raise OTPRateLimitExceeded(3600)
