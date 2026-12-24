"""Regression tests for shipping gaps found in the shipping audit."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.shipping.credentials import (
    BRIDGE_FIELDS,
    NATIVE_FIELDS,
    apply_credentials,
    schema,
)
from apps.shipping.models import Shipment, ShippingProvider, ShippingWebhookEvent
from apps.shipping.providers.configured_http import ConfiguredHTTPShippingAdapter
from apps.shipping.providers.registry import registry
from apps.shipping.tests.test_shipment_flow import (
    pack_and_ship,
    shipping_webhook,
)
from apps.shipping.tests.test_shipment_flow import (
    shipment_setup as _shipment_setup,
)

pytestmark = pytest.mark.django_db
shipment_setup = _shipment_setup


def test_seller_can_retry_a_failed_shipment(shipment_setup):
    provider = shipment_setup["provider"]
    provider.configuration["fail_shipment_creation"] = True
    provider.save(update_fields=("configuration", "updated_at"))
    assert pack_and_ship(shipment_setup, 0, "retry-1").status_code == 503
    shipment = Shipment.objects.get()
    assert shipment.status == Shipment.Status.FAILED

    provider.configuration["fail_shipment_creation"] = False
    provider.save(update_fields=("configuration", "updated_at"))
    seller_order = shipment_setup["seller_orders"][0]
    client = shipment_setup["seller_clients"][seller_order.seller_id]
    retried = client.post(
        "/api/v1/seller/shipments/",
        {"seller_order": str(seller_order.id), "idempotency_key": "retry-2"},
        format="json",
    )
    assert retried.status_code in (200, 201), retried.json()
    assert Shipment.objects.count() == 1
    shipment.refresh_from_db()
    assert shipment.status == Shipment.Status.LABEL_READY
    assert shipment.failure_code == ""


def test_incomplete_package_data_fails_instead_of_sticking_in_creating(
    shipment_setup,
):
    seller_order = shipment_setup["seller_orders"][0]
    for item in seller_order.items.all():
        item.variant_snapshot = {**item.variant_snapshot, "weight": "0"}
        item.save(update_fields=("variant_snapshot",))
    response = pack_and_ship(shipment_setup, 0, "bad-weight")
    assert response.status_code == 400
    shipment = Shipment.objects.get()
    assert shipment.status == Shipment.Status.FAILED
    assert shipment.failure_code == "shipment_data_incomplete"


def test_customer_does_not_see_seller_cost_or_booking_internals(shipment_setup):
    assert pack_and_ship(shipment_setup, 0).status_code == 201
    order = shipment_setup["client"].get(
        f"/api/v1/orders/{shipment_setup['order_id']}/"
    )
    assert order.status_code == 200, order.json()
    shipments = [
        shipment
        for seller_order in order.json()["data"]["seller_orders"]
        for shipment in seller_order["shipments"]
    ]
    assert shipments
    for shipment in shipments:
        for field in ("provider_rate", "failure_code", "selection_reason", "customs"):
            assert field not in shipment
        assert set(shipment["provider_snapshot"]) <= {"code", "name"}
        assert shipment["tracking_number"]

    seller_order = shipment_setup["seller_orders"][0]
    seller = shipment_setup["seller_clients"][seller_order.seller_id]
    own = seller.get("/api/v1/seller/shipments/").json()["data"]["results"][0]
    assert "provider_rate" in own


def test_failed_webhook_is_reprocessed_when_the_carrier_retries(shipment_setup):
    assert pack_and_ship(shipment_setup, 0).status_code == 201
    shipment = Shipment.objects.get()
    payload = {
        "event": "shipment.updated",
        "shipment": {
            "provider_shipment_id": "not-yet-known",
            "event_id": "retry-event-1",
            "status": "in_transit",
            "occurred_at": (timezone.now() + timedelta(minutes=1)).isoformat(),
        },
    }
    first = shipping_webhook(
        shipment_setup["client"], shipment.provider, payload, "retry-webhook"
    )
    assert first.status_code == 400
    assert ShippingWebhookEvent.objects.get().status == "failed"

    payload["shipment"]["provider_shipment_id"] = shipment.provider_shipment_id
    retried = shipping_webhook(
        shipment_setup["client"], shipment.provider, payload, "retry-webhook"
    )
    assert retried.status_code == 200, retried.json()
    assert ShippingWebhookEvent.objects.get().status == "processed"
    shipment.refresh_from_db()
    assert shipment.status == Shipment.Status.IN_TRANSIT


def test_creating_a_global_default_clears_the_previous_one():
    from apps.shipping.serializers import ShippingProviderSerializer

    ShippingProvider.objects.update(is_global_default=False)
    first = ShippingProvider.objects.create(
        name="First default", code="first-default", adapter_code="manual"
    )
    first.is_global_default = True
    first.save()
    serializer = ShippingProviderSerializer(
        data={
            "name": "Second default",
            "code": "second-default",
            "adapter_code": "manual",
            "is_global_default": True,
        }
    )
    assert serializer.is_valid(), serializer.errors
    serializer.save()
    assert list(
        ShippingProvider.objects.filter(is_global_default=True).values_list(
            "code", flat=True
        )
    ) == ["second-default"]


@pytest.mark.parametrize("adapter", sorted(registry.codes()))
def test_every_carrier_has_its_own_credential_fields(adapter):
    fields = schema(adapter)["fields"]
    keys = [field["key"] for field in fields if field["key"] != "webhook_secret"]
    if adapter == "manual":
        assert keys == []
    elif adapter in NATIVE_FIELDS:
        assert keys == [key for key, _ in NATIVE_FIELDS[adapter]]
    elif adapter == "custom_http":
        assert keys == ["bridge_token"]
    else:
        # Every named bridge carrier asks for its own carrier-issued values.
        assert keys[0] == "bridge_token"
        assert keys[1:] == [key for key, _ in BRIDGE_FIELDS[adapter]]
        assert len(keys) > 1


def test_bridge_forwards_carrier_specific_credentials_but_not_bridge_token():
    provider = ShippingProvider.objects.create(
        name="DTDC bridge",
        code="dtdc-bridge",
        adapter_code="dtdc",
        configuration={"rate_endpoint": "https://bridge.example.test/rate"},
    )
    provider.encrypted_credentials = apply_credentials(
        provider,
        "dtdc",
        {
            "bridge_token": "bridge-secret",
            "api_key": "dtdc-key",
            "customer_code": "CUST01",
        },
    )
    provider.save()
    sent = {}

    def transport(url, payload, headers, timeout):
        sent.update(payload=payload, headers=headers)
        return {"healthy": True}

    adapter = ConfiguredHTTPShippingAdapter(transport=transport)
    adapter._call(provider, "rate_endpoint", {"weight": "1"})
    assert sent["headers"]["Authorization"] == "Bearer bridge-secret"
    assert sent["payload"]["carrier_credentials"] == {
        "api_key": "dtdc-key",
        "customer_code": "CUST01",
    }
    assert "bridge-secret" not in str(sent["payload"])
