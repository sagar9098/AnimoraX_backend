"""Shared transport for hosted gateways. Credentials never enter public responses."""

import json
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request

from apps.common.outbound import urlopen

from .base import BasePaymentProviderAdapter, PaymentProviderError
from .helpers import environment_secret


def path_id(value):
    return quote(str(value), safe="")


def payment_reference(payment):
    return f"{payment.id}-{payment.attempt_count}"


def amount(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite() or result < 0:
            raise ValueError
        return result
    except (ValueError, ArithmeticError) as error:
        raise PaymentProviderError("invalid_provider_response") from error


def hosted_url(value):
    parsed = urlparse(str(value))
    if parsed.scheme != "https" or not parsed.hostname or parsed.username:
        raise PaymentProviderError("invalid_checkout_url")
    return str(value)


class JsonHostedAdapter(BasePaymentProviderAdapter):
    def _request(self, provider, method, path, payload=None, idempotency_key=None):
        secret = environment_secret(
            provider.key_secret_env_var, "credentials_unavailable"
        )
        headers = {"Authorization": f"Bearer {secret}", "Accept": "application/json"}
        if idempotency_key:
            headers["X-Idempotency-Key"] = str(idempotency_key)
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        request = Request(
            f"{self.default_base_url}/{path}", data=data, headers=headers, method=method
        )
        try:
            with urlopen(request, timeout=15) as response:
                result = json.loads(response.read())
            if not isinstance(result, dict):
                raise ValueError
            return result
        except (HTTPError, URLError, TimeoutError, ValueError) as error:
            raise PaymentProviderError("provider_unavailable") from error

    def _data(self, provider, method, path, payload=None):
        result = self._request(provider, method, path, payload)
        if result.get("status") not in (True, "success") or not isinstance(
            result.get("data"), dict
        ):
            raise PaymentProviderError("invalid_provider_response")
        return result["data"]

    @staticmethod
    def customer_email(payment):
        email = payment.order.user.email
        if not email:
            raise PaymentProviderError("customer_email_required")
        return email
