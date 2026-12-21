from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.shipping.providers.base import ShipmentRequest, ShippingProviderError
from apps.shipping.providers.easyship import NativeEasyshipAdapter


class Journal:
    def __init__(self):
        self.data = {}

    def save(self, **values):
        self.data.update(values)


def purchased():
    return {
        "shipment": {
            "easyship_shipment_id": "ES123",
            "label_state": "generated",
            "trackings": [{"tracking_number": "AWB123"}],
            "shipping_documents": [
                {"category": "label", "url": "https://labels.example/123.pdf"}
            ],
        }
    }


@pytest.fixture
def booking():
    source = {
        "recipient_name": "Seller",
        "address_line_1": "1 Street",
        "city": "London",
        "postal_code": "SW1A 1AA",
        "country_code": "GB",
        "mobile_number": "+44123456789",
        "email": "seller@example.test",
    }
    request = ShipmentRequest(
        internal_shipment_id="shipment-1",
        warehouse=None,
        origin=source,
        destination={**source, "recipient_name": "Buyer"},
        items=(
            {
                "name": "Cotton shirt",
                "quantity": "2",
                "unit_price": "5",
                "hs_code": "610910",
            },
        ),
        declared_value=Decimal("10"),
        packages=(
            {
                "weight": "1",
                "dimensions": {"length": "10", "width": "8", "height": "5"},
            },
        ),
        seller_order=SimpleNamespace(order=SimpleNamespace(currency="GBP")),
    )
    return SimpleNamespace(configuration={}), request, Journal()


def test_native_easyship_purchase_uses_fixed_courier_and_real_label(booking):
    provider, request, journal = booking
    adapter = NativeEasyshipAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(provider, method, path, payload=None):
        calls.append((method, path))
        if path == "rates":
            assert payload["parcels"][0]["items"][0]["declared_customs_value"] == 5
            return {
                "rates": [
                    {
                        "currency": "GBP",
                        "total_charge": 7,
                        "courier_service": {"id": "service-123"},
                    }
                ]
            }
        if method == "POST":
            assert payload["courier_settings"]["allow_fallback"] is False
            assert payload["shipping_settings"]["buy_label"] is True
            return purchased()
        return purchased()

    adapter._call = call
    result = adapter.create_shipment(provider, request)
    assert result.provider_shipment_id == "ES123"
    assert result.tracking_number == "AWB123"
    adapter.create_shipment(provider, request)
    assert calls.count(("POST", "shipments")) == 1


def test_easyship_uncertain_creation_requires_exact_existing_reference(booking):
    provider, request, journal = booking
    journal.save(phase="creating")
    adapter = NativeEasyshipAdapter(journal_factory=lambda *args: journal)

    def call(provider, method, path, payload=None):
        assert method == "GET"
        if path == "shipments":
            return {
                "shipments": [
                    {
                        "easyship_shipment_id": "ES123",
                        "metadata": {"animorax_shipment_id": "shipment-1"},
                    }
                ]
            }
        return purchased()

    adapter._call = call
    assert adapter.create_shipment(provider, request).tracking_number == "AWB123"


def test_easyship_unknown_booking_never_recreates_postage(booking):
    provider, request, journal = booking
    journal.save(phase="creating")
    adapter = NativeEasyshipAdapter(journal_factory=lambda *args: journal)
    adapter._call = lambda *args: {"shipments": []}
    with pytest.raises(ShippingProviderError, match="reconciliation"):
        adapter.create_shipment(provider, request)


@pytest.mark.parametrize("state", ["not_created", "generating", "failed"])
def test_easyship_pending_label_is_not_reported_as_ready(state):
    row = purchased()["shipment"]
    row["label_state"] = state
    with pytest.raises(ShippingProviderError, match="pending_or_failed"):
        NativeEasyshipAdapter._result(row)


def test_easyship_cancel_requires_carrier_confirmation():
    adapter = NativeEasyshipAdapter()
    calls = []

    def call(provider, method, path, payload=None):
        calls.append(method)
        if method == "POST":
            return {"success": {"message": "Shipment successfully cancelled"}}
        return {
            "shipment": {
                "label_state": "generated",
                "delivery_state": "info_received",
                "shipment_state": "cancelling" if len(calls) > 1 else "created",
            }
        }

    adapter._call = call
    with pytest.raises(ShippingProviderError, match="cancellation_pending"):
        adapter.cancel_shipment(
            SimpleNamespace(), SimpleNamespace(provider_shipment_id="ES123")
        )


def test_easyship_refuses_cancel_after_carrier_dispatch():
    adapter = NativeEasyshipAdapter()
    adapter._call = lambda *args: {
        "shipment": {
            "label_state": "generated",
            "delivery_state": "in_transit_to_customer",
        }
    }
    with pytest.raises(ShippingProviderError, match="not_cancellable"):
        adapter.cancel_shipment(
            SimpleNamespace(), SimpleNamespace(provider_shipment_id="ES123")
        )


def test_easyship_tracking_requires_matching_shipment_and_real_timestamp():
    adapter = NativeEasyshipAdapter()
    adapter._call = lambda *args: {
        "shipment": {
            "easyship_shipment_id": "ES123",
            "delivery_state": "delivered",
            "updated_at": "2026-12-21T10:00:00Z",
        }
    }
    result = adapter.track_shipment(
        SimpleNamespace(), SimpleNamespace(provider_shipment_id="ES123")
    )
    assert result.status == "delivered"
    assert result.occurred_at.isoformat() == "2026-12-21T10:00:00+00:00"
