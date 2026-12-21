from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.shipping.providers.australia_post import NativeAustraliaPostAdapter
from apps.shipping.providers.base import ShipmentRequest, ShippingProviderError


class Journal:
    def __init__(self):
        self.data = {}

    def save(self, **values):
        self.data.update(values)


@pytest.fixture
def booking():
    source = {
        "recipient_name": "Seller",
        "address_line_1": "1 Street",
        "city": "Melbourne",
        "state": "VIC",
        "postal_code": "3000",
        "country_code": "AU",
    }
    request = ShipmentRequest(
        internal_shipment_id="shipment-1",
        warehouse=None,
        origin=source,
        destination={**source, "recipient_name": "Buyer"},
        items=(),
        declared_value=Decimal("10"),
        packages=(
            {
                "weight": "1",
                "dimensions": {"length": "10", "width": "8", "height": "5"},
            },
        ),
        seller_order=SimpleNamespace(order=SimpleNamespace(currency="AUD")),
    )
    return SimpleNamespace(configuration={"product_id": "T28S"}), request, Journal()


def account():
    return {
        "postage_products": [
            {
                "product_id": "T28S",
                "group": "Parcel Post",
                "contract": {"expired": False},
            }
        ]
    }


def test_native_auspost_manifests_real_order_and_resumes_label(booking):
    provider, request, journal = booking
    adapter = NativeAustraliaPostAdapter(journal_factory=lambda *args: journal)
    adapter._account = lambda *args: account()
    calls = []

    def call(provider, method, path, payload=None):
        calls.append((method, path))
        if path == "orders":
            assert payload["payment_method"] == "CHARGE_TO_ACCOUNT"
            assert payload["shipments"][0]["items"][0]["product_id"] == "T28S"
            return {
                "order": {
                    "order_id": "AP123",
                    "shipments": [
                        {
                            "shipment_id": "SHIP123",
                            "items": [{"tracking_details": {"article_id": "TRACK123"}}],
                        }
                    ],
                }
            }
        assert path == "labels" or path == "labels/LABEL123"
        return {
            "labels": [
                {
                    "request_id": "LABEL123",
                    "status": "AVAILABLE",
                    "url": "https://auspost.com.au/123.pdf",
                }
            ]
        }

    adapter._call = call
    result = adapter.create_shipment(provider, request)
    assert result.provider_shipment_id == "SHIP123"
    assert result.tracking_number == "TRACK123"
    adapter.create_shipment(provider, request)
    assert calls.count(("POST", "orders")) == 1
    assert ("GET", "labels/LABEL123") in calls


def test_unknown_manifest_result_never_recreates_paid_order(booking):
    provider, request, journal = booking
    journal.save(phase="creating")
    adapter = NativeAustraliaPostAdapter(journal_factory=lambda *args: journal)
    adapter._call = lambda *args: pytest.fail("must not call carrier")
    with pytest.raises(ShippingProviderError, match="reconciliation"):
        adapter.create_shipment(provider, request)


def test_pending_label_keeps_actual_manifest_and_request_reference(booking):
    provider, request, journal = booking
    journal.save(
        phase="manifested",
        shipment_id="SHIP123",
        order_id="AP123",
        awb="TRACK123",
        product_group="Parcel Post",
    )
    adapter = NativeAustraliaPostAdapter(journal_factory=lambda *args: journal)
    adapter._call = lambda *args: {
        "labels": [{"request_id": "LABEL123", "status": "PENDING"}]
    }
    with pytest.raises(ShippingProviderError, match="label_pending"):
        adapter.create_shipment(provider, request)
    assert journal.data["label_request_id"] == "LABEL123"


def test_auspost_manifest_is_not_voided_using_unmanifested_delete(booking):
    provider, _, _ = booking
    with pytest.raises(ShippingProviderError, match="requires_carrier_support"):
        NativeAustraliaPostAdapter().cancel_shipment(provider, SimpleNamespace())


def test_auspost_rejects_international_address(booking):
    _, request, _ = booking
    with pytest.raises(ShippingProviderError, match="domestic_australia_only"):
        NativeAustraliaPostAdapter._address({**request.origin, "country_code": "NZ"})


def test_auspost_rejects_expired_or_credit_blocked_account(booking, monkeypatch):
    provider, _, _ = booking
    adapter = NativeAustraliaPostAdapter()
    monkeypatch.setenv(
        "AUS_TEST",
        '{"api_key":"fixture","password":"fixture","account_number":"0001234567"}',
    )
    provider.credential_env_var = "AUS_TEST"
    adapter._call = lambda *args: {
        "account_number": "0001234567",
        "expired": False,
        "credit_blocked": True,
    }
    with pytest.raises(ShippingProviderError, match="account_unavailable"):
        adapter.check_health(provider)


def test_auspost_tracking_uses_carrier_event_time(booking):
    provider, _, _ = booking
    adapter = NativeAustraliaPostAdapter()
    adapter._call = lambda *args: {
        "tracking_results": [
            {
                "tracking_id": "TRACK123",
                "trackable_items": [
                    {
                        "article_id": "TRACK123",
                        "status": "Delivered",
                        "events": [
                            {
                                "date": "2026-12-21T10:00:00+11:00",
                                "description": "Delivered",
                                "location": "Melbourne",
                            }
                        ],
                    }
                ],
            }
        ]
    }
    result = adapter.track_shipment(
        provider, SimpleNamespace(tracking_number="TRACK123")
    )
    assert result.status == "delivered"
    assert result.occurred_at.utcoffset().total_seconds() == 39600
