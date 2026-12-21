import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.shipping.providers.base import (
    ShipmentRequest,
    ShippingProviderError,
    ShippingRequest,
)
from apps.shipping.providers.shiprocket import NativeShiprocketAdapter


class Journal:
    def __init__(self):
        self.data = {}

    def save(self, **values):
        self.data.update(values)


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setenv(
        "SHIPROCKET_NATIVE_TEST",
        json.dumps(
            {
                "email": "synthetic@example.com",
                "password": "synthetic-password",
                "pickup_location": "DemoWarehouse",
            }
        ),
    )
    provider = SimpleNamespace(
        pk="provider-1", credential_env_var="SHIPROCKET_NATIVE_TEST", configuration={}
    )
    warehouse = SimpleNamespace(country_code="IN", postal_code="452001")
    destination = {
        "recipient_name": "Test Buyer",
        "address_line_1": "10 Road",
        "city": "Delhi",
        "state": "Delhi",
        "postal_code": "110001",
        "country_code": "IN",
        "mobile_number": "9999999999",
    }
    request = ShipmentRequest(
        internal_shipment_id="12345678-1234-1234-1234-123456789012",
        seller_order=SimpleNamespace(created_at=datetime(2026, 12, 21, tzinfo=UTC)),
        warehouse=warehouse,
        destination=destination,
        items=(
            {"name": "Product", "sku": "SKU-1", "quantity": "2", "unit_price": "50"},
        ),
        declared_value=Decimal("100"),
        cod=True,
        packages=(
            {
                "weight": "1",
                "dimensions": {"length": "10", "width": "10", "height": "5"},
            },
        ),
    )
    return provider, request, Journal()


def transport_for_booking(calls, *, label_fails=False):
    def transport(method, url, payload=None, headers=None):
        path = url.split("/v1/external/")[1]
        calls.append((method, path, payload))
        if path == "auth/login":
            return 200, {"token": "synthetic-token"}
        assert headers == {"Authorization": "Bearer synthetic-token"}
        if path == "settings/company/pickup":
            return 200, {
                "data": {
                    "shipping_address": [
                        {"pickup_location": "DemoWarehouse", "pin_code": "452001"}
                    ]
                }
            }
        if path == "courier/serviceability/":
            return 200, {
                "data": {
                    "available_courier_companies": [
                        {"courier_company_id": 3, "rate": "40", "cod": 1}
                    ]
                }
            }
        if path == "orders/create/adhoc":
            assert payload["billing_customer_name"] == "Test"
            assert payload["order_items"][0]["units"] == 2
            assert payload["payment_method"] == "COD"
            assert payload["breadth"] == "10"
            return 200, {"order_id": 10, "shipment_id": 20}
        if path == "shipments/20":
            return 200, {"data": {"awb": ""}}
        if path == "courier/assign/awb":
            assert payload["courier_id"] == 3
            return 200, {
                "awb_assign_status": 1,
                "response": {"data": {"awb_code": "AWB-1"}},
            }
        if path == "courier/generate/label":
            if label_fails:
                raise ShippingProviderError("network_error")
            return 200, {
                "label_created": 1,
                "label_url": "https://labels.example/20.pdf",
            }
        if path == "courier/generate/pickup":
            return 200, {"pickup_status": 1}
        raise AssertionError(path)

    return transport


def test_native_booking_uses_carrier_endpoints_and_preserves_progress(setup):
    provider, request, journal = setup
    calls = []
    adapter = NativeShiprocketAdapter(
        transport_for_booking(calls), lambda *args: journal
    )
    result = adapter.create_shipment(provider, request)
    assert result.provider_shipment_id == "20"
    assert result.tracking_number == "AWB-1"
    assert result.label_url == "https://labels.example/20.pdf"
    assert journal.data["phase"] == "ready"
    adapter.create_shipment(provider, request)
    assert sum(path == "orders/create/adhoc" for _, path, _ in calls) == 1


def test_label_failure_retry_does_not_book_or_buy_awb_twice(setup):
    provider, request, journal = setup
    calls = []
    adapter = NativeShiprocketAdapter(
        transport_for_booking(calls, label_fails=True), lambda *args: journal
    )
    with pytest.raises(ShippingProviderError, match="network_error"):
        adapter.create_shipment(provider, request)
    assert journal.data["awb"] == "AWB-1"
    adapter.transport = transport_for_booking(calls)
    adapter.create_shipment(provider, request)
    assert sum(path == "orders/create/adhoc" for _, path, _ in calls) == 1
    assert sum(path == "courier/assign/awb" for _, path, _ in calls) == 1


def test_unknown_booking_outcome_never_blindly_creates_again(setup):
    provider, request, journal = setup
    journal.save(phase="creating", courier_id=3)
    adapter = NativeShiprocketAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(*args):
        calls.append(args)
        return 200, {"data": []}

    adapter._call = call
    with pytest.raises(ShippingProviderError, match="booking_requires_reconciliation"):
        adapter.create_shipment(provider, request)
    assert all(args[1] == "GET" for args in calls)


def test_rate_selects_cod_compatible_courier_and_valid_price(setup):
    provider, request, _ = setup
    adapter = NativeShiprocketAdapter()

    def call(*args):
        if args[2] == "settings/company/pickup":
            return 200, {
                "data": {
                    "shipping_address": [
                        {"pickup_location": "DemoWarehouse", "pin_code": "452001"}
                    ]
                }
            }
        assert args[1:3] == ("GET", "courier/serviceability/")
        return 200, {
            "data": {
                "available_courier_companies": [
                    {"courier_company_id": 1, "rate": "NaN", "cod": 1},
                    {"courier_company_id": 2, "rate": "5", "cod": 0},
                    {
                        "courier_company_id": 3,
                        "rate": "40",
                        "cod": 1,
                        "estimated_delivery_days": "3",
                    },
                ]
            }
        }

    adapter._call = call
    rate = adapter.get_rate(
        provider,
        ShippingRequest(
            warehouse=request.warehouse,
            destination=request.destination,
            weight=Decimal("1"),
            cod=True,
        ),
    )
    assert rate.rate == Decimal("40")
    assert rate.supports_cod


@pytest.mark.parametrize("http_status", [200, 202, 204])
def test_cancel_requires_documented_confirmation(setup, http_status):
    provider, _, _ = setup
    adapter = NativeShiprocketAdapter()
    adapter._call = lambda *args: (http_status, {})
    shipment = SimpleNamespace(provider_snapshot={"native_booking": {"order_id": 10}})
    if http_status == 204:
        assert adapter.cancel_shipment(provider, shipment).status == "cancelled"
    else:
        with pytest.raises(ShippingProviderError, match="confirmation"):
            adapter.cancel_shipment(provider, shipment)


def test_reverse_and_fractional_units_fail_before_booking(setup):
    provider, request, _ = setup
    from dataclasses import replace

    adapter = NativeShiprocketAdapter()
    with pytest.raises(ShippingProviderError, match="domestic_forward"):
        adapter._payload(provider, replace(request, reverse=True))
    with pytest.raises(ShippingProviderError, match="invalid_shiprocket_package"):
        adapter._payload(provider, replace(request, items=({"quantity": "1.5"},)))


def test_native_webhook_has_correct_status_and_india_timezone():
    payload = {
        "awb": "AWB-1",
        "shipment_status_id": 18,
        "current_status": "IN TRANSIT",
        "current_timestamp": "2026-12-21 10:00:00",
    }
    event = NativeShiprocketAdapter.normalize_webhook(payload)
    assert event["shipment"]["tracking_number"] == "AWB-1"
    assert event["shipment"]["status"] == "in_transit"
    assert event["shipment"]["occurred_at"] == "2026-12-21T10:00:00+05:30"
    payload["shipment_status_id"] = 16
    assert (
        NativeShiprocketAdapter.normalize_webhook(payload)["event"]
        == "tracking.unmapped"
    )


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"awb": "AWB-1"},
        {"awb": "AWB-1", "shipment_status_id": 18, "current_timestamp": "invalid"},
    ],
)
def test_invalid_native_webhook_is_rejected(payload):
    with pytest.raises(ShippingProviderError):
        NativeShiprocketAdapter.normalize_webhook(payload)


def test_native_webhook_requires_configured_account_token(monkeypatch):
    from apps.shipping.services.webhooks import (
        ShippingWebhookSignatureError,
        _verify_signature,
    )

    provider = SimpleNamespace(
        adapter_code="shiprocket_native", webhook_secret_env_var="NATIVE_WEBHOOK_TEST"
    )
    monkeypatch.setenv("NATIVE_WEBHOOK_TEST", "synthetic-webhook-token")
    _verify_signature(provider, b"{}", "", {"X-Api-Key": "synthetic-webhook-token"})
    for headers in ({}, {"X-Api-Key": "wrong"}):
        with pytest.raises(ShippingWebhookSignatureError):
            _verify_signature(provider, b"{}", "", headers)


def test_pickup_location_must_match_the_priced_origin(setup):
    provider, request, _ = setup
    adapter = NativeShiprocketAdapter()
    adapter._call = lambda *args: (
        200,
        {
            "data": {
                "shipping_address": [
                    {"pickup_location": "DemoWarehouse", "pin_code": "400001"}
                ]
            }
        },
    )
    with pytest.raises(ShippingProviderError, match="postcode_mismatch"):
        adapter._pickup(provider, request.warehouse)
