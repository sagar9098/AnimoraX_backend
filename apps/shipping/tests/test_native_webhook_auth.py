"""Functional verification of documented provider webhook authentication."""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from apps.shipping.providers.base import ShippingProviderError
from apps.shipping.providers.easypost import NativeEasyPostAdapter
from apps.shipping.providers.shippo import NativeShippoAdapter

NOW = datetime(2026, 12, 21, 10, tzinfo=UTC)
BODY = b'{"fixture":"tracking-event"}'
SECRET = "test-only-webhook-secret"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr("django.utils.timezone.now", lambda: NOW)


def ep_headers(sent=NOW, path="/api/shipping/webhooks/easypost/"):
    timestamp = format_datetime(sent)
    signature = hmac.new(
        SECRET.encode(), (timestamp + "POST" + path).encode() + BODY, hashlib.sha256
    ).hexdigest()
    return {
        "X-Timestamp": timestamp,
        "X-Path": path,
        "X-Hmac-Signature-V2": "hmac-sha256-hex=" + signature,
    }


def test_easypost_accepts_documented_v2_headers():
    headers = ep_headers()
    NativeEasyPostAdapter.verify_webhook(SECRET, BODY, headers, headers["X-Path"])


@pytest.mark.parametrize("age", [61, -31])
def test_easypost_rejects_outside_freshness_window(age):
    headers = ep_headers(NOW - timedelta(seconds=age))
    with pytest.raises(ShippingProviderError, match="invalid_webhook_signature"):
        NativeEasyPostAdapter.verify_webhook(SECRET, BODY, headers, headers["X-Path"])


def test_easypost_rejects_body_or_path_mismatch():
    headers = ep_headers()
    with pytest.raises(ShippingProviderError):
        NativeEasyPostAdapter.verify_webhook(
            SECRET, BODY + b" ", headers, headers["X-Path"]
        )
    with pytest.raises(ShippingProviderError):
        NativeEasyPostAdapter.verify_webhook(SECRET, BODY, headers, "/wrong-path/")


def shippo_headers(sent=NOW):
    timestamp = str(int(sent.timestamp()))
    signature = hmac.new(
        SECRET.encode(), timestamp.encode() + b"." + BODY, hashlib.sha256
    ).hexdigest()
    return {"Shippo-Auth-Signature": "t=" + timestamp + ",v1=" + signature}


def test_shippo_accepts_documented_signed_event():
    NativeShippoAdapter.verify_webhook(SECRET, BODY, shippo_headers())


@pytest.mark.parametrize("age", [301, -31])
def test_shippo_rejects_outside_freshness_window(age):
    with pytest.raises(ShippingProviderError, match="invalid_webhook_signature"):
        NativeShippoAdapter.verify_webhook(
            SECRET, BODY, shippo_headers(NOW - timedelta(seconds=age))
        )


def test_shippo_rejects_body_mismatch_and_missing_authentication():
    with pytest.raises(ShippingProviderError):
        NativeShippoAdapter.verify_webhook(SECRET, BODY + b" ", shippo_headers())
    with pytest.raises(ShippingProviderError):
        NativeShippoAdapter.verify_webhook(SECRET, BODY, {})
