"""HTTPS client for the author's CodeCanyon licence server."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request

from django.conf import settings

from apps.common.outbound import urlopen


class LicenceServerError(Exception):
    """The licence server rejected the request; the message is buyer-safe."""


class LicenceServerUnavailable(LicenceServerError):
    """The licence server could not be reached; retry later."""


class LicenceServerRejected(LicenceServerError):
    """A definitive rejection, distinct from a temporary provider/network outage."""


def _base_url():
    base = (settings.LICENSE_SERVER_URL or "").strip().rstrip("/")
    if not base:
        raise LicenceServerUnavailable(
            "The licence server address is not configured (LICENSE_SERVER_URL)."
        )
    parts = urlsplit(base)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if parts.scheme != "https" and not (settings.DEBUG and local):
        raise LicenceServerUnavailable("The licence server must use HTTPS.")
    return base


def _error_message(payload):
    error = payload.get("error") if isinstance(payload, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    if isinstance(details, dict):
        for value in details.values():
            if isinstance(value, list) and value:
                return str(value[0])
            if value:
                return str(value)
    if isinstance(details, str) and details:
        return details
    return "The licence server rejected the request."


def call(endpoint, payload, *, timeout=None):
    url = f"{_base_url()}/{endpoint.strip('/')}/"
    request = Request(
        url,
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": f"AnimoraX/{settings.APP_VERSION}",
        },
    )
    timeout = timeout or settings.LICENSE_CLIENT_TIMEOUT_SECONDS
    try:
        with urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except HTTPError as error:
        try:
            body = json.load(error)
        except (json.JSONDecodeError, ValueError):
            body = {}
        if error.code in {400, 403, 404, 409}:
            details = (
                body.get("error", {}).get("details")
                if isinstance(body, dict) and isinstance(body.get("error"), dict)
                else None
            )
            # A proxy 404/403 or malformed request is not an authoritative licence
            # revocation. Only the licence service's explicit rejection clears it.
            if isinstance(details, dict) and (
                "license" in details or "entitlement" in details
            ):
                raise LicenceServerRejected(_error_message(body)) from error
            raise LicenceServerError(_error_message(body)) from error
        if error.code == 429:
            raise LicenceServerUnavailable(
                "Too many licence requests. Please try again in a few minutes."
            ) from error
        raise LicenceServerUnavailable(
            "The licence server is temporarily unavailable."
        ) from error
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
        raise LicenceServerUnavailable(
            "The licence server could not be reached."
        ) from error
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise LicenceServerUnavailable("The licence server sent an invalid response.")
    return data
