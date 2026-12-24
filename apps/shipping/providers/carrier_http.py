"""Bounded carrier JSON transport, including Delhivery's form-encoded API."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from apps.common.outbound import urlopen

from .base import ShippingProviderError


def request_pdf(url, headers=None):
    request = Request(url, headers={"Accept": "application/pdf", **(headers or {})})
    try:
        with urlopen(request, timeout=20) as response:
            data = response.read(5_000_001)
        if len(data) > 5_000_000 or not data.startswith(b"%PDF-"):
            raise ShippingProviderError("invalid_label")
        return data
    except HTTPError as error:
        raise ShippingProviderError(f"http_{error.code}") from None
    except (URLError, TimeoutError, OSError):
        raise ShippingProviderError("network_error") from None


def request_carrier(method, url, payload=None, headers=None, *, form=False):
    body = None
    if method == "GET" and payload:
        url += ("&" if "?" in url else "?") + urlencode(payload)
    elif payload is not None:
        body = (urlencode(payload) if form else json.dumps(payload)).encode()
    request = Request(
        url,
        data=body,
        method=method,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded"
            if form
            else "application/json",
            **(headers or {}),
        },
    )
    try:
        with urlopen(request, timeout=20) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ShippingProviderError("invalid_response")
            status = response.status
        data = json.loads(raw) if raw else {}
        if not isinstance(data, (dict, list)):
            raise ValueError
        return status, data
    except HTTPError as error:
        raise ShippingProviderError(f"http_{error.code}") from None
    except (URLError, TimeoutError, OSError):
        raise ShippingProviderError("network_error") from None
    except (ValueError, UnicodeError):
        raise ShippingProviderError("invalid_response") from None
