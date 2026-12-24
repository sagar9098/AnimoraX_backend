from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from apps.returns.models import ReversePickup
from apps.shipping.models import Shipment
from apps.shipping.providers.base import ShippingProviderError
from apps.shipping.providers.native import BookingJournal


@pytest.fixture
def record(monkeypatch):
    row = SimpleNamespace(provider_snapshot={"existing": "preserved"})
    row.save = lambda **kwargs: None
    manager = SimpleNamespace(get=lambda **kwargs: row)
    manager.select_for_update = lambda: manager
    monkeypatch.setattr(Shipment, "objects", manager)
    monkeypatch.setattr(
        "apps.shipping.providers.native.transaction.atomic", nullcontext
    )
    return row


def test_progress_survives_adapter_recreation_and_preserves_snapshot(record):
    provider = SimpleNamespace(pk="provider-1")
    journal = BookingJournal("shipment-1", provider)
    journal.save(phase="creating")
    journal.save(order_id=10, shipment_id=20, phase="created")
    resumed = BookingJournal("shipment-1", provider)
    assert resumed.data["order_id"] == 10
    assert resumed.data["shipment_id"] == 20
    assert record.provider_snapshot["existing"] == "preserved"


def test_progress_cannot_be_reused_by_a_different_carrier(record):
    BookingJournal("shipment-1", SimpleNamespace(pk="provider-1")).save(
        phase="creating"
    )
    with pytest.raises(ShippingProviderError, match="requires_reconciliation"):
        BookingJournal("shipment-1", SimpleNamespace(pk="provider-2"))


def test_reverse_booking_uses_its_own_record(record, monkeypatch):
    reverse = SimpleNamespace(provider_snapshot={"existing": "reverse"})
    reverse.save = lambda **kwargs: None
    manager = SimpleNamespace(get=lambda **kwargs: reverse)
    manager.select_for_update = lambda: manager
    monkeypatch.setattr(ReversePickup, "objects", manager)
    provider = SimpleNamespace(pk="provider-1")
    BookingJournal("return-1", provider, reverse=True).save(
        transaction_id="transaction-1"
    )
    assert (
        reverse.provider_snapshot["native_booking"]["transaction_id"] == "transaction-1"
    )
    assert "native_booking" not in record.provider_snapshot


def test_pending_booking_cannot_be_resumed_using_replaced_carrier_credentials(record):
    from apps.shipping.credentials import apply_credentials

    provider = SimpleNamespace(
        pk="provider-1", adapter_code="shippo_native", encrypted_credentials=b""
    )
    provider.encrypted_credentials = apply_credentials(
        provider, provider.adapter_code, {"api_token": "first-account"}
    )
    BookingJournal("shipment-1", provider).save(phase="creating")
    provider.encrypted_credentials = apply_credentials(
        provider, provider.adapter_code, {"api_token": "different-account"}
    )
    with pytest.raises(ShippingProviderError, match="requires_reconciliation"):
        BookingJournal("shipment-1", provider)


def test_webhook_rotation_does_not_change_the_carrier_booking_identity(record):
    from apps.shipping.credentials import apply_credentials

    provider = SimpleNamespace(
        pk="provider-1", adapter_code="shippo_native", encrypted_credentials=b""
    )
    provider.encrypted_credentials = apply_credentials(
        provider,
        provider.adapter_code,
        {"api_token": "same-account", "webhook_secret": "old-hook"},
    )
    BookingJournal("shipment-1", provider).save(phase="creating")
    provider.encrypted_credentials = apply_credentials(
        provider, provider.adapter_code, {"webhook_secret": "new-hook"}
    )
    assert BookingJournal("shipment-1", provider).data["phase"] == "creating"
