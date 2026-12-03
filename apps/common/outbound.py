"""HTTPS egress with public DNS pinning, bounded responses and no redirects.

Resolve once, validate every answer, and connect to that exact IP while retaining
the original TLS hostname. This also closes DNS rebinding and redirect SSRF.
"""

import http.client
import ipaddress
import socket
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from django.conf import settings


def validate_public_url(url, *, resolve=False, allow_local=False):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").encode("idna").decode("ascii").lower()
        local = (
            allow_local and settings.DEBUG and host in {"localhost", "127.0.0.1", "::1"}
        )
        if (
            parsed.scheme != "https" and not (local and parsed.scheme == "http")
        ) or not host:
            raise ValueError("A public HTTPS URL is required.")
        if (
            parsed.username
            or parsed.password
            or parsed.fragment
            or any(ord(c) < 33 for c in url)
            or "\\" in url
        ):
            raise ValueError(
                "URL credentials, fragments and control characters are not allowed."
            )
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not local and (
            host == "localhost" or host.endswith((".localhost", ".local", ".internal"))
        ):
            raise ValueError("Private destinations are not allowed.")
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        addresses = [str(literal)] if literal else []
        if resolve and not addresses:
            addresses = list(
                dict.fromkeys(
                    item[4][0]
                    for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                )
            )
        if not local and any(
            not ipaddress.ip_address(address).is_global for address in addresses
        ):
            raise ValueError("Private destinations are not allowed.")
        if resolve and not addresses:
            raise ValueError("The destination could not be resolved.")
        return parsed, host, port, addresses
    except (ValueError, UnicodeError, OSError) as error:
        raise ValueError(
            "A resolvable public HTTPS destination is required."
        ) from error


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise URLError(
            "Outbound redirects are disabled; configure the final HTTPS endpoint."
        )


class BoundedResponse:
    def __init__(self, response):
        self.response = response
        self.remaining = 8 * 1024 * 1024

    def read(self, size=-1):
        body = self.response.read(
            min(size, self.remaining + 1) if size >= 0 else self.remaining + 1
        )
        self.remaining -= len(body)
        if self.remaining < 0:
            self.response.close()
            raise URLError("Provider response exceeds the allowed size.")
        return body

    def __getattr__(self, name):
        return getattr(self.response, name)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.response.close()


def urlopen(request, timeout=15, **kwargs):
    if not isinstance(request, Request):
        request = Request(request)
    try:
        parsed, host, port, addresses = validate_public_url(
            request.full_url, resolve=True, allow_local=True
        )
    except ValueError as error:
        raise URLError(str(error)) from error
    address = addresses[0]

    class PinnedHTTPS(http.client.HTTPSConnection):
        def connect(self):
            self.sock = socket.create_connection(
                (address, port), self.timeout, self.source_address
            )
            self.sock = self._context.wrap_socket(self.sock, server_hostname=host)

    class PinnedHTTP(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.create_connection(
                (address, port), self.timeout, self.source_address
            )

    class SecureHTTPS(HTTPSHandler):
        def https_open(self, req):
            return self.do_open(PinnedHTTPS, req, context=self._context)

    class LocalHTTP(HTTPHandler):
        def http_open(self, req):
            return self.do_open(PinnedHTTP, req)

    opener = build_opener(ProxyHandler({}), NoRedirect(), SecureHTTPS(), LocalHTTP())
    return BoundedResponse(opener.open(request, timeout=min(timeout, 120)))
