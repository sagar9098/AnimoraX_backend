from .custom_http import CustomHTTPOTPAdapter
from .msg91 import MSG91OTPAdapter
from .twilio_verify import TwilioVerifyOTPAdapter

_adapter_factories = {
    "custom_http": CustomHTTPOTPAdapter,
    "msg91": MSG91OTPAdapter,
    "twilio_verify": TwilioVerifyOTPAdapter,
}


def register_adapter(adapter_code, factory):
    _adapter_factories[adapter_code] = factory


def unregister_adapter(adapter_code):
    _adapter_factories.pop(adapter_code, None)


def get_adapter(adapter_code):
    factory = _adapter_factories.get(adapter_code)
    if factory is None:
        raise LookupError(f"No OTP adapter is registered for {adapter_code}.")
    return factory()
