import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request

from django.conf import settings

from apps.common.outbound import urlopen

from .base import BaseOTPProviderAdapter, OTPProviderError, OTPSendResult


def post_json(url, payload, headers, timeout):
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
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


class CustomHTTPOTPAdapter(BaseOTPProviderAdapter):
    def __init__(self, transport=post_json):
        self.transport = transport

    def send_otp(self, provider, mobile_number, otp_code):
        configuration = provider.configuration
        endpoint = configuration.get("endpoint", "")
        parsed_endpoint = urlparse(endpoint)

        is_local_development = settings.DEBUG and parsed_endpoint.hostname in {
            "localhost",
            "127.0.0.1",
        }
        if parsed_endpoint.scheme != "https" and not is_local_development:
            raise OTPProviderError("invalid_endpoint")

        credential = os.getenv(provider.credential_env_var, "")
        if provider.credential_env_var and not credential:
            raise OTPProviderError("missing_credentials")

        headers = {"Content-Type": "application/json"}
        if credential:
            header_name = configuration.get("auth_header", "Authorization")
            auth_scheme = configuration.get("auth_scheme", "Bearer")
            headers[header_name] = f"{auth_scheme} {credential}".strip()

        payload = {
            configuration.get("mobile_field", "mobile_number"): mobile_number,
            configuration.get("otp_field", "otp"): otp_code,
        }
        timeout = min(int(configuration.get("timeout_seconds", 10)), 30)
        response_data = self.transport(
            endpoint,
            payload,
            headers,
            timeout,
        )
        reference_field = configuration.get("reference_field", "message_id")

        return OTPSendResult(
            provider_reference=str(response_data.get(reference_field, "")),
        )
