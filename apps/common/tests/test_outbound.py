import io
from unittest.mock import patch
from urllib.error import URLError

import pytest
from django.test import override_settings

from apps.common.outbound import (
    BoundedResponse,
    NoRedirect,
    urlopen,
    validate_public_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/",
        "https://[::ffff:127.0.0.1]/",
        "file:///etc/passwd",
        "http://example.com",
        "https://user:password@example.com",
        "https://app.internal/",
        "https://example.com/\\@127.0.0.1",
        "https://example.com/\nfoo",
    ],
)
def test_rejects_unsafe_destinations(url):
    with pytest.raises(ValueError):
        validate_public_url(url)


def test_dns_mixed_private_answers_are_rejected_before_connection():
    answers = [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("127.0.0.1", 443))]
    with (
        patch("apps.common.outbound.socket.getaddrinfo", return_value=answers),
        patch("apps.common.outbound.socket.create_connection") as connect,
    ):
        with pytest.raises(URLError):
            urlopen("https://public.example.test")
        connect.assert_not_called()


def test_redirects_and_oversized_responses_are_blocked():
    with pytest.raises(URLError):
        NoRedirect().redirect_request(
            None, None, 302, "redirect", {}, "https://127.0.0.1"
        )
    response = BoundedResponse(io.BytesIO(b"x" * 20))
    response.remaining = 10
    with pytest.raises(URLError):
        response.read()


@override_settings(DEBUG=False)
def test_production_never_allows_local_development_http():
    with pytest.raises(ValueError):
        validate_public_url("http://localhost:9000", allow_local=True)
