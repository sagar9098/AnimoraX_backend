import hashlib
import hmac
import os

from .base import PaymentProviderError


def environment_secret(variable_name, error_code):
    if not variable_name:
        raise PaymentProviderError(error_code)
    value = os.getenv(variable_name)
    if not value:
        raise PaymentProviderError(error_code)
    return value


def hmac_matches(secret, message, signature):
    expected = hmac.new(
        secret.encode("utf-8"),
        message,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def major_amount(minor_amount):
    from decimal import Decimal

    return (Decimal(str(minor_amount)) / Decimal("100")).quantize(Decimal("0.01"))


def minor_amount(major):
    return int((major * 100).to_integral_exact())
