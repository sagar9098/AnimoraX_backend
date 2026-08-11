from dataclasses import dataclass


@dataclass(frozen=True)
class OTPSendResult:
    provider_reference: str = ""


@dataclass(frozen=True)
class OTPVerifyResult:
    verified: bool


class OTPProviderError(Exception):
    def __init__(self, error_code="provider_error"):
        self.error_code = error_code
        super().__init__(error_code)


class BaseOTPProviderAdapter:
    def send_otp(self, provider, mobile_number, otp_code):
        raise NotImplementedError

    def verify_otp(self, provider, mobile_number, otp_code):
        raise NotImplementedError
