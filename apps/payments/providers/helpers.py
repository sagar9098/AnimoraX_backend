import hashlib
import hmac
import os
from urllib.parse import urlparse

from .base import PaymentProviderError


def environment_secret(variable_name, error_code):
    if not variable_name:
        raise PaymentProviderError(error_code)
    value = os.getenv(variable_name)
    if not value:
        raise PaymentProviderError(error_code)
    return value


def provider_secret(provider, name, error_code):
    from ..credentials import credential

    return credential(provider, name, error_code)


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


ZERO_DECIMAL_CURRENCIES = {
    "BIF",
    "CLP",
    "DJF",
    "GNF",
    "JPY",
    "KMF",
    "KRW",
    "MGA",
    "PYG",
    "RWF",
    "UGX",
    "VND",
    "VUV",
    "XAF",
    "XOF",
    "XPF",
}


def currency_minor_amount(major, currency):
    if currency.upper() in ZERO_DECIMAL_CURRENCIES:
        return int(major.to_integral_exact())
    return minor_amount(major)


def currency_major_amount(minor, currency):
    from decimal import Decimal

    value = Decimal(str(minor))
    if currency.upper() in ZERO_DECIMAL_CURRENCIES:
        return value.quantize(Decimal("0.01"))
    return (value / Decimal("100")).quantize(Decimal("0.01"))


def checkout_url(provider, payment, name="return_url"):
    template = provider.configuration.get(name, "")
    if not template:
        raise PaymentProviderError("checkout_url_unavailable")
    try:
        value = template.format(
            payment_id=payment.id,
            order_id=payment.order_id,
        )
    except (KeyError, ValueError) as error:
        raise PaymentProviderError("checkout_url_invalid") from error
    parsed = urlparse(value)
    if getattr(payment.order, "guest_email", ""):
        parsed = parsed._replace(
            path=f"/guest/orders/{payment.order_id}", query="", fragment=""
        )
        value = parsed.geturl()
    if not (
        parsed.scheme == "https"
        or (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"})
    ):
        raise PaymentProviderError("checkout_url_invalid")
    return value
