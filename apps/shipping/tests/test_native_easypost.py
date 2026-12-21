from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.shipping.providers.base import ShipmentRequest, ShippingProviderError
from apps.shipping.providers.easypost import NativeEasyPostAdapter
from apps.shipping.services.provider_selector import _normalized_destination


class Journal:
    def __init__(self):
        self.data = {}

    def save(self, **values):
        self.data.update(values)


@pytest.fixture
def setup():
    provider = SimpleNamespace(configuration={})
    origin = {
        "recipient_name": "Store",
        "address_line_1": "1 Road",
        "city": "City",
        "state": "CA",
        "postal_code": "94104",
        "country_code": "US",
    }
    destination = {**origin, "recipient_name": "Buyer", "postal_code": "90277"}
    request = ShipmentRequest(
        internal_shipment_id="test-shipment",
        warehouse=None,
        seller_order=SimpleNamespace(order=SimpleNamespace(currency="USD")),
        origin=origin,
        destination=destination,
        items=(),
        declared_value=Decimal("20"),
        packages=(
            {
                "weight": "1",
                "dimensions": {"length": "10", "width": "10", "height": "5"},
            },
        ),
    )
    return provider, request, Journal()


def test_native_parcel_converts_kg_cm_to_ounces_inches(setup):
    provider, request, _ = setup
    result = NativeEasyPostAdapter()._body(
        provider,
        origin=request.origin,
        destination=request.destination,
        package=request.packages[0],
    )
    assert result["shipment"]["parcel"]["length"] == "4.0"
    assert Decimal(result["shipment"]["parcel"]["weight"]) == Decimal("35.2739619496")
    assert result["shipment"]["options"]["label_format"] == "PDF"


def test_customs_needs_explicit_signer_and_preserves_declared_currency(setup):
    provider, request, _ = setup
    destination = {**request.destination, "country_code": "CA"}
    adapter = NativeEasyPostAdapter()
    kwargs = dict(
        origin=request.origin,
        destination=destination,
        package=request.packages[0],
        customs={
            "currency": "CAD",
            "items": [
                {
                    "name": "Goods",
                    "quantity": "2",
                    "unit_price": "10",
                    "weight": "0.5",
                    "hs_code": "123456",
                    "country_of_origin": "US",
                }
            ],
        },
    )
    with pytest.raises(ShippingProviderError, match="customs_declaration_required"):
        adapter._body(provider, **kwargs)
    provider.configuration = {
        "customs_signer": "Configured merchant",
        "customs_certify": True,
    }
    item = adapter._body(provider, **kwargs)["shipment"]["customs_info"][
        "customs_items"
    ][0]
    assert item["currency"] == "CAD"
    assert item["value"] == "20"
    assert Decimal(item["weight"]) == Decimal("35.2739619496")


def test_postage_purchase_is_not_replayed_after_unknown_result(setup):
    provider, request, journal = setup
    journal.save(shipment_id="shp_123", phase="purchasing")
    adapter = NativeEasyPostAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(*args):
        calls.append(args)
        return {"id": "shp_123", "rates": []}

    adapter._call = call
    with pytest.raises(ShippingProviderError, match="reconciliation"):
        adapter.create_shipment(provider, request)
    assert [args[1] for args in calls] == ["GET"]


def test_native_purchase_sends_selected_rate_and_returns_real_label(setup):
    provider, request, journal = setup
    adapter = NativeEasyPostAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(provider, method, path, payload=None):
        calls.append((method, path))
        if method == "POST" and path == "shipments":
            return {"id": "shp_123"}
        if method == "GET":
            return {
                "id": "shp_123",
                "rates": [
                    {
                        "id": "rate_123",
                        "currency": "USD",
                        "rate": "5.50",
                        "service": "Ground",
                        "carrier": "USPS",
                    }
                ],
            }
        assert path == "shipments/shp_123/buy"
        assert payload == {"rate": {"id": "rate_123"}}
        return {
            "tracking_code": "AWB-123",
            "postage_label": {"label_pdf_url": "https://labels.example/123.pdf"},
        }

    adapter._call = call
    result = adapter.create_shipment(provider, request)
    assert result.tracking_number == "AWB-123"
    assert journal.data["phase"] == "ready"
    assert calls == [
        ("POST", "shipments"),
        ("GET", "shipments/shp_123"),
        ("POST", "shipments/shp_123/buy"),
    ]


def test_return_label_uses_original_addresses_as_required_by_carrier(setup):
    from dataclasses import replace

    provider, request, journal = setup
    provider.configuration = {"return_services": ["USPS:Ground"]}
    adapter = NativeEasyPostAdapter(journal_factory=lambda *args: journal)
    journal.save(shipment_id="shp_123", phase="rated")
    seen = {}
    original = adapter._body

    def body(*args, **kwargs):
        result = original(*args, **kwargs)
        seen.update(result["shipment"])
        return result

    adapter._body = body
    adapter._call = lambda *args: {
        "tracking_code": "AWB-123",
        "postage_label": {"label_url": "https://labels.example/123.pdf"},
    }
    adapter.create_shipment(
        provider,
        replace(
            request,
            origin=request.destination,
            destination=request.origin,
            reverse=True,
        ),
    )
    assert seen["from_address"]["name"] == "Store"
    assert seen["to_address"]["name"] == "Buyer"
    assert seen["is_return"] is True


@pytest.mark.parametrize("status", ["submitted", "refunded", "rejected"])
def test_refund_only_marks_cancelled_when_confirmed(setup, status):
    provider, _, _ = setup
    adapter = NativeEasyPostAdapter()
    calls = []

    def call(*args):
        calls.append(args[1])
        return {"refund_status": status}

    adapter._call = call
    shipment = SimpleNamespace(provider_shipment_id="shp_123")
    if status == "refunded":
        assert adapter.cancel_shipment(provider, shipment).status == "cancelled"
    else:
        with pytest.raises(ShippingProviderError):
            adapter.cancel_shipment(provider, shipment)
    assert calls == ["GET"]


def test_rate_context_preserves_full_address_without_unknown_fields():
    value = _normalized_destination(
        {
            "country_code": "us",
            "postal_code": "94104",
            "recipient_name": "Buyer",
            "address_line_1": "1 Main Street",
            "mobile_number": "123",
            "untrusted": "ignored",
        }
    )
    assert value["address_line_1"] == "1 Main Street"
    assert value["recipient_name"] == "Buyer"
    assert "untrusted" not in value
