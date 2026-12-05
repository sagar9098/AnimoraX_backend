"""Transport and normalization shared by the regional hosted integrations."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode
from urllib.request import Request

from apps.common.outbound import urlopen

from .base import BasePaymentProviderAdapter, PaymentProviderError
from .helpers import environment_secret


def request_json(url, payload=None, headers=None, form=False, method="POST"):
    data = None
    headers = {"Accept": "application/json", **(headers or {})}
    if payload is not None:
        if method == "GET":
            url += "?" + urlencode(payload)
        else:
            data = urlencode(payload).encode() if form else json.dumps(payload).encode()
            headers["Content-Type"] = (
                "application/x-www-form-urlencoded" if form else "application/json"
            )
    try:
        with urlopen(
            Request(url, data=data, headers=headers, method=method), timeout=15
        ) as response:
            result = json.loads(response.read())
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        raise PaymentProviderError("provider_unavailable") from error


def decode_payload(raw):
    try:
        decoded = raw.decode()
        value = (
            json.loads(decoded)
            if decoded.lstrip().startswith("{")
            else {key: values[-1] for key, values in parse_qs(decoded).items()}
        )
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (ValueError, UnicodeError) as error:
        raise PaymentProviderError("invalid_webhook_payload") from error


def normalized(result):
    return {
        "event_type": "payment.captured",
        "provider_order_id": result.provider_order_id,
        "provider_payment_id": result.provider_payment_id,
        "amount": str(result.amount),
        "currency": result.currency,
        "status": result.status,
        "major_amount": True,
    }


def callback_url(provider):
    from urllib.parse import urlparse

    url = provider.configuration.get("callback_url", "")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username:
        raise PaymentProviderError("callback_url_required")
    return url


class RegionalAdapter(BasePaymentProviderAdapter):
    decode_webhook = staticmethod(decode_payload)

    def key_id(self, provider):
        return environment_secret(provider.key_id_env_var, "credentials_unavailable")

    def secret(self, provider):
        return environment_secret(
            provider.key_secret_env_var, "credentials_unavailable"
        )

    def verify_payment(self, provider, payment, provider_payment_id, signature):
        if provider_payment_id != payment.provider_order_id:
            raise PaymentProviderError("payment_reference_mismatch")
        return self.verified(provider, payment.provider_order_id)

    def create_refund(self, provider, payment, refund):
        raise PaymentProviderError("refund_requires_merchant_dashboard")
