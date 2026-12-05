import base64
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request

from apps.common.outbound import urlopen

from .base import (
    BaseOTPProviderAdapter,
    OTPProviderError,
    OTPSendResult,
    OTPVerifyResult,
)

TWILIO_VERIFY_BASE_URL = "https://verify.twilio.com/v2/Services"


def post_form(url, payload, username, password, timeout):
    credentials = base64.b64encode(f"{username}:{password}".encode()).decode()
    request = Request(
        url,
        data=urlencode(payload).encode(),
        headers={
            "Accept": "application/json",
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310
            response_body = response.read().decode("utf-8")
    except HTTPError as error:
        raise OTPProviderError(f"http_{error.code}") from error
    except (TimeoutError, URLError) as error:
        raise OTPProviderError("network_error") from error

    try:
        return json.loads(response_body) if response_body else {}
    except json.JSONDecodeError as error:
        raise OTPProviderError("invalid_response") from error


class TwilioVerifyOTPAdapter(BaseOTPProviderAdapter):
    def __init__(self, transport=post_form):
        self.transport = transport

    def _configuration(self, provider):
        configuration = provider.configuration
        username_env_var = configuration.get("username_env_var", "")
        username = os.getenv(username_env_var, "")
        password = os.getenv(provider.credential_env_var, "")
        service_sid = configuration.get("service_sid", "")

        if (
            not username_env_var
            or not provider.credential_env_var
            or not username
            or not password
        ):
            raise OTPProviderError("missing_credentials")
        if not service_sid:
            raise OTPProviderError("missing_service")

        timeout = min(int(configuration.get("timeout_seconds", 10)), 30)
        return username, password, service_sid, timeout

    def send_otp(self, provider, mobile_number, otp_code=None):
        username, password, service_sid, timeout = self._configuration(provider)
        endpoint = (
            f"{TWILIO_VERIFY_BASE_URL}/{quote(service_sid, safe='')}/Verifications"
        )
        response_data = self.transport(
            endpoint,
            {
                "To": mobile_number,
                "Channel": provider.configuration.get("channel", "sms"),
            },
            username,
            password,
            timeout,
        )

        if response_data.get("status") != "pending":
            raise OTPProviderError("twilio_rejected")

        return OTPSendResult(
            provider_reference=str(response_data.get("sid", "")),
        )

    def verify_otp(self, provider, mobile_number, otp_code):
        username, password, service_sid, timeout = self._configuration(provider)
        endpoint = (
            f"{TWILIO_VERIFY_BASE_URL}/{quote(service_sid, safe='')}/VerificationCheck"
        )
        response_data = self.transport(
            endpoint,
            {
                "To": mobile_number,
                "Code": otp_code,
            },
            username,
            password,
            timeout,
        )
        return OTPVerifyResult(
            verified=response_data.get("status") == "approved",
        )
