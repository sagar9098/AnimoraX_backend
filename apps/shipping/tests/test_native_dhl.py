import base64
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.shipping.providers.base import ShipmentRequest, ShippingProviderError
from apps.shipping.providers.dhl import NativeDHLExpressAdapter


class Journal:
    def __init__(self):
        self.data = {}

    def save(self, **values):
        self.data.update(values)


@pytest.fixture
def booking(monkeypatch):
    monkeypatch.setenv(
        "TEST_DHL_CREDENTIALS",
        '{"username":"fixture","password":"fixture","account_number":"123456789"}',
    )
    provider = SimpleNamespace(
        configuration={}, credential_env_var="TEST_DHL_CREDENTIALS"
    )
    origin = {
        "recipient_name": "Seller",
        "address_line_1": "1 Street",
        "city": "London",
        "postal_code": "SW1A 1AA",
        "country_code": "GB",
        "mobile_number": "+44123456789",
    }
    request = ShipmentRequest(
        internal_shipment_id="shipment-1",
        warehouse=None,
        origin=origin,
        destination={**origin, "recipient_name": "Buyer"},
        items=(),
        declared_value=Decimal("10"),
        packages=(
            {
                "weight": "1",
                "dimensions": {"length": "10", "width": "8", "height": "5"},
            },
        ),
        seller_order=SimpleNamespace(
            order=SimpleNamespace(currency="GBP"),
            seller_order_number="SELLER-123",
            created_at=datetime(2026, 12, 21, tzinfo=UTC),
        ),
    )
    return provider, request, Journal()


def rate():
    return {
        "products": [
            {
                "productCode": "N",
                "totalPrice": [
                    {"currencyType": "BILLC", "priceCurrency": "GBP", "price": "5.25"}
                ],
            }
        ]
    }


def test_dhl_direct_booking_uses_real_pdf_and_persists_awb(booking):
    provider, request, journal = booking
    adapter = NativeDHLExpressAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(provider, method, path, payload=None):
        calls.append(path)
        if path == "rates":
            assert payload["unitOfMeasurement"] == "metric"
            return rate()
        assert path == "shipments"
        assert payload["productCode"] == "N"
        assert payload["pickup"]["isRequested"] is False
        assert payload["customerReferences"][0]["value"] == "shipment-1"
        return {
            "shipmentTrackingNumber": "1234567890",
            "documents": [
                {
                    "typeCode": "label",
                    "imageFormat": "PDF",
                    "content": base64.b64encode(b"%PDF-1.4\ncarrier-label").decode(),
                }
            ],
        }

    adapter._call = call
    result = adapter.create_shipment(provider, request)
    assert result.label_content.startswith(b"%PDF-")
    assert result.tracking_number == "1234567890"
    with pytest.raises(ShippingProviderError, match="reconciliation"):
        adapter.create_shipment(provider, request)
    assert calls.count("shipments") == 1


def test_dhl_uncertain_create_does_not_repeat_external_booking(booking):
    provider, request, journal = booking
    adapter = NativeDHLExpressAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(provider, method, path, payload=None):
        calls.append(path)
        if path == "rates":
            return rate()
        raise ShippingProviderError("network_error")

    adapter._call = call
    with pytest.raises(ShippingProviderError, match="network_error"):
        adapter.create_shipment(provider, request)
    with pytest.raises(ShippingProviderError, match="reconciliation"):
        adapter.create_shipment(provider, request)
    assert calls.count("shipments") == 1


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-1"])
def test_invalid_carrier_rate_is_not_accepted(amount):
    data = rate()
    data["products"][0]["totalPrice"][0]["price"] = amount
    assert NativeDHLExpressAdapter._product(data, "GBP", "") is None


def test_dhl_uses_billing_currency_not_a_base_currency_quote():
    data = rate()
    data["products"][0]["totalPrice"][0]["currencyType"] = "BASEC"
    assert NativeDHLExpressAdapter._product(data, "GBP", "") is None


def test_dhl_customs_uses_version_341_export_array(booking):
    _, request, _ = booking
    object.__setattr__(
        request,
        "customs",
        {
            "incoterm": "DAP",
            "items": [
                {
                    "name": "Cotton shirt",
                    "quantity": "2",
                    "unit_price": "5",
                    "weight": "0.2",
                    "hs_code": "610910",
                    "country_of_origin": "IN",
                }
            ],
        },
    )
    declaration = NativeDHLExpressAdapter._declaration(request)
    assert declaration["invoice"] == {"number": "SELLER-123", "date": "2026-12-21"}
    assert declaration["lineItems"][0]["quantity"] == {
        "value": 2,
        "unitOfMeasurement": "PCS",
    }
    assert declaration["lineItems"][0]["weight"]["netValue"] == 0.4


def test_pickup_cancel_is_not_reported_as_shipment_void(booking):
    provider, _, _ = booking
    with pytest.raises(ShippingProviderError, match="requires_dhl_support"):
        NativeDHLExpressAdapter().cancel_shipment(provider, SimpleNamespace())


def test_dhl_tracking_prefers_latest_known_event_with_actual_offset(booking):
    provider, _, _ = booking
    adapter = NativeDHLExpressAdapter()
    adapter._call = lambda *args: {
        "shipments": [
            {
                "shipmentTrackingNumber": "123",
                "events": [
                    {
                        "date": "2026-12-21",
                        "time": "10:00:00",
                        "GMTOffset": "+05:30",
                        "typeCode": "OK",
                    },
                    {
                        "date": "2026-12-20",
                        "time": "10:00:00",
                        "GMTOffset": "+05:30",
                        "typeCode": "PU",
                    },
                ],
            }
        ]
    }
    result = adapter.track_shipment(provider, SimpleNamespace(tracking_number="123"))
    assert result.status == "delivered"
    assert result.occurred_at.utcoffset().total_seconds() == 19800


def test_dhl_transport_uses_official_host_and_basic_credentials(booking, monkeypatch):
    provider, _, _ = booking
    monkeypatch.setenv(
        "TEST_DHL_CREDENTIALS",
        '{"username":"test-user","password":"test-secret","account_number":"123456789"}',
    )
    calls = []

    def transport(method, url, payload, headers):
        calls.append((url, payload, headers))
        return 200, {"referenceData": []}

    adapter = NativeDHLExpressAdapter(transport=transport)
    assert adapter.check_health(provider)
    assert calls[0][0] == "https://express.api.dhl.com/mydhlapi/reference-data"
    assert calls[0][1] == {"datasetName": "productCode"}
    assert calls[0][2]["x-version"] == "3.4.1"
    assert (
        calls[0][2]["Authorization"]
        == "Basic " + base64.b64encode(b"test-user:test-secret").decode()
    )
