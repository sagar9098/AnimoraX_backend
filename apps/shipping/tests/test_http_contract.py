from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.shipping.providers.base import ShippingProviderError, ShippingRequest
from apps.shipping.providers.configured_http import ConfiguredHTTPShippingAdapter


def provider():
    return SimpleNamespace(
        credential_env_var="",
        configuration={
            "rate_endpoint": "https://bridge.example/rates",
            "shipment_cancel_endpoint": "https://bridge.example/cancel",
            "tracking_endpoint": "https://bridge.example/track",
        },
    )


@pytest.mark.parametrize("response", [{}, [], {"success": False}, {"error": "denied"}])
def test_cancellation_requires_positive_provider_confirmation(response):
    adapter = ConfiguredHTTPShippingAdapter(transport=lambda *args: response)
    shipment = SimpleNamespace(
        provider_shipment_id="shipment-1", tracking_number="awb-1"
    )
    with pytest.raises(ShippingProviderError):
        adapter.cancel_shipment(provider(), shipment)


def test_cancelled_response_is_preserved():
    adapter = ConfiguredHTTPShippingAdapter(
        transport=lambda *args: {"status": "cancelled"}
    )
    shipment = SimpleNamespace(
        provider_shipment_id="shipment-1", tracking_number="awb-1"
    )
    assert adapter.cancel_shipment(provider(), shipment).status == "cancelled"


@pytest.mark.parametrize("rate", ["NaN", "Infinity", "-1", "invalid"])
def test_bridge_cannot_return_invalid_shipping_price(rate, monkeypatch):
    monkeypatch.setattr(
        "apps.shipping.services.packages.warehouse_address", lambda _: {}
    )
    adapter = ConfiguredHTTPShippingAdapter(
        transport=lambda *args: {"serviceable": True, "rate": rate}
    )
    request = ShippingRequest(
        warehouse=SimpleNamespace(postal_code="452001"),
        destination={"postal_code": "110001"},
        weight=Decimal("1"),
    )
    with pytest.raises(ShippingProviderError, match="invalid_rate_response"):
        adapter.get_rate(provider(), request)


def test_string_false_is_not_a_serviceable_destination(monkeypatch):
    monkeypatch.setattr(
        "apps.shipping.services.packages.warehouse_address", lambda _: {}
    )
    adapter = ConfiguredHTTPShippingAdapter(
        transport=lambda *args: {"serviceable": "false", "rate": "10"}
    )
    request = ShippingRequest(
        warehouse=SimpleNamespace(postal_code="452001"),
        destination={},
        weight=Decimal("1"),
    )
    with pytest.raises(ShippingProviderError, match="invalid_rate_response"):
        adapter.get_rate(provider(), request)


def test_tracking_requires_provider_status():
    adapter = ConfiguredHTTPShippingAdapter(transport=lambda *args: {})
    shipment = SimpleNamespace(
        provider_shipment_id="shipment-1", tracking_number="awb-1"
    )
    with pytest.raises(ShippingProviderError, match="invalid_tracking_response"):
        adapter.track_shipment(provider(), shipment)
