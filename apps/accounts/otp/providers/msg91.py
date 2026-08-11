import os
from math import ceil
from urllib.parse import urlencode

from django.conf import settings

from .base import BaseOTPProviderAdapter, OTPProviderError, OTPSendResult
from .custom_http import post_json

MSG91_SEND_OTP_ENDPOINT = "https://control.msg91.com/api/v5/otp"


class MSG91OTPAdapter(BaseOTPProviderAdapter):
    def __init__(self, transport=post_json):
        self.transport = transport

    def send_otp(self, provider, mobile_number, otp_code):
        credential = os.getenv(provider.credential_env_var, "")
        if not provider.credential_env_var or not credential:
            raise OTPProviderError("missing_credentials")

        template_id = provider.configuration.get("template_id", "")
        if not template_id:
            raise OTPProviderError("missing_template")

        query = urlencode(
            {
                "template_id": template_id,
                "mobile": mobile_number.lstrip("+"),
                "authkey": credential,
                "otp": otp_code,
                "otp_expiry": max(
                    1,
                    ceil(settings.OTP_EXPIRY_SECONDS / 60),
                ),
            }
        )
        response_data = self.transport(
            f"{MSG91_SEND_OTP_ENDPOINT}?{query}",
            provider.configuration.get("variables", {}),
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            min(int(provider.configuration.get("timeout_seconds", 10)), 30),
        )

        if str(response_data.get("type", "")).casefold() != "success":
            raise OTPProviderError("msg91_rejected")

        return OTPSendResult(
            provider_reference=str(response_data.get("message", "")),
        )
