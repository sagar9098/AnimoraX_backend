from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.shipping.providers.base import ShipmentRequest, ShippingProviderError
from apps.shipping.providers.shippo import NativeShippoAdapter


class Journal:
    def __init__(self):
        self.data = {}

    def save(self, **values):
        self.data.update(values)


@pytest.fixture
def setup():
    provider = SimpleNamespace(configuration={})
    source = {
        "recipient_name": "Seller",
        "address_line_1": "1 Street",
        "city": "City",
        "postal_code": "94104",
        "country_code": "US",
    }
    request = ShipmentRequest(
        internal_shipment_id="shipment-1",
        seller_order=SimpleNamespace(order=SimpleNamespace(currency="USD")),
        warehouse=None,
        origin=source,
        destination={**source, "recipient_name": "Buyer"},
        items=(),
        declared_value=Decimal("10"),
        packages=(
            {
                "weight": "1",
                "dimensions": {"length": "10", "width": "10", "height": "5"},
            },
        ),
    )
    return provider, request, Journal()


def test_native_shippo_purchase_saves_real_transaction_and_label(setup):
    provider, request, journal = setup
    adapter = NativeShippoAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(provider, method, path, payload=None):
        calls.append((method, path))
        if method == "POST" and path == "shipments/":
            assert payload["parcels"][0]["distance_unit"] == "cm"
            assert payload["parcels"][0]["mass_unit"] == "kg"
            return {"object_id": "shipment-123"}
        if path == "shipments/shipment-123/":
            return {
                "object_id": "shipment-123",
                "rates": [
                    {
                        "object_id": "rate-123",
                        "amount": "5",
                        "currency": "USD",
                        "servicelevel": {"token": "usps_priority"},
                    }
                ],
            }
        if method == "POST" and path == "transactions/":
            assert payload["rate"] == "rate-123"
            assert payload["metadata"] == "shipment-1"
            return {"object_id": "transaction-123"}
        assert path == "transactions/transaction-123/"
        return {
            "status": "SUCCESS",
            "tracking_number": "AWB-123",
            "label_url": "https://labels.example/123.pdf",
        }

    adapter._call = call
    result = adapter.create_shipment(provider, request)
    assert result.provider_shipment_id == "transaction-123"
    assert result.tracking_number == "AWB-123"
    assert journal.data["phase"] == "ready"
    adapter.create_shipment(provider, request)
    assert calls.count(("POST", "transactions/")) == 1


def test_unknown_postage_result_is_reconciled_without_duplicate_purchase(setup):
    provider, request, journal = setup
    journal.save(shipment_id="shipment-123", rate_id="rate-123", phase="purchasing")
    adapter = NativeShippoAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(*args):
        calls.append(args[1])
        return {"results": []}

    adapter._call = call
    with pytest.raises(ShippingProviderError, match="reconciliation"):
        adapter.create_shipment(provider, request)
    assert calls == ["GET"]


def test_unknown_postage_result_can_resume_exact_transaction(setup):
    provider, request, journal = setup
    journal.save(shipment_id="shipment-123", rate_id="rate-123", phase="purchasing")
    adapter = NativeShippoAdapter(journal_factory=lambda *args: journal)

    def call(provider, method, path, payload=None):
        assert method == "GET"
        if path == "transactions/":
            return {
                "results": [{"object_id": "transaction-123", "metadata": "shipment-1"}]
            }
        return {
            "status": "SUCCESS",
            "tracking_number": "AWB-123",
            "label_url": "https://labels.example/123.pdf",
        }

    adapter._call = call
    assert adapter.create_shipment(provider, request).tracking_number == "AWB-123"


@pytest.mark.parametrize("status", ["QUEUED", "WAITING", "ERROR"])
def test_unconfirmed_postage_never_generates_fake_tracking(setup, status):
    provider, request, journal = setup
    journal.save(shipment_id="shipment-123", transaction_id="transaction-123")
    adapter = NativeShippoAdapter(journal_factory=lambda *args: journal)
    adapter._call = lambda *args: {"status": status}
    with pytest.raises(ShippingProviderError, match="unconfirmed"):
        adapter.create_shipment(provider, request)


def test_shippo_tracking_normalizes_out_for_delivery():
    event = NativeShippoAdapter.normalize_webhook(
        {
            "event": "track_updated",
            "data": {
                "tracking_number": "AWB-123",
                "tracking_status": {
                    "status": "TRANSIT",
                    "status_date": "2026-12-21T10:00:00Z",
                    "substatus": {"code": "out_for_delivery"},
                },
            },
        }
    )
    assert event["shipment"]["status"] == "out_for_delivery"


def test_shippo_refund_callback_confirms_cancellation():
    event = NativeShippoAdapter.normalize_webhook(
        {
            "event": "transaction_updated",
            "data": {
                "tracking_number": "AWB-123",
                "status": "REFUNDED",
                "object_updated": "2026-12-21T10:00:00Z",
            },
        }
    )
    assert event["shipment"]["status"] == "cancelled"


def test_native_refund_unknown_result_is_not_sent_twice(setup):
    provider, _, journal = setup
    journal.save(refund_request_sent=True)
    adapter = NativeShippoAdapter(journal_factory=lambda *args: journal)
    calls = []

    def call(*args):
        calls.append(args[1])
        return {"status": "SUCCESS"}

    adapter._call = call
    with pytest.raises(ShippingProviderError, match="reconciliation"):
        adapter.cancel_shipment(
            provider,
            SimpleNamespace(pk="shipment-1", provider_shipment_id="transaction-123"),
        )
    assert calls == ["GET"]


def test_native_refund_resumes_saved_pending_refund_without_resubmission(setup):
    provider, _, journal = setup
    journal.save(refund_request_sent=True, refund_id="refund-123")
    adapter = NativeShippoAdapter(journal_factory=lambda *args: journal)

    def call(provider, method, path, payload=None):
        assert method == "GET"
        if path == "refunds/refund-123/":
            return {"status": "SUCCESS"}
        return {"status": "SUCCESS"}

    adapter._call = call
    result = adapter.cancel_shipment(
        provider,
        SimpleNamespace(pk="shipment-1", provider_shipment_id="transaction-123"),
    )
    assert result.status == "cancelled"
