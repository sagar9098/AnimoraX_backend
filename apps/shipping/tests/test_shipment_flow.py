import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE
from apps.orders.models import OrderStatus, SellerOrder
from apps.orders.tests.factories import build_order_setup
from apps.shipping.models import (
    Shipment,
    ShipmentTrackingEvent,
    ShippingProvider,
    ShippingProviderAttempt,
    ShippingServiceArea,
    ShippingWebhookEvent,
)

pytestmark = pytest.mark.django_db

WEBHOOK_SECRET = "phase10-shipping-webhook-secret"


@pytest.fixture
def shipment_setup(monkeypatch):
    monkeypatch.setenv("PHASE10_SHIPPING_WEBHOOK_SECRET", WEBHOOK_SECRET)
    setup = build_order_setup()
    provider = ShippingProvider.objects.get(code="order-manual")
    provider.webhook_secret_env_var = "PHASE10_SHIPPING_WEBHOOK_SECRET"
    provider.save(update_fields=("webhook_secret_env_var", "updated_at"))
    quote = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {
            "address": str(setup["address"].id),
            "payment_method": "cod",
        },
        format="json",
    )
    assert quote.status_code == 201, quote.json()
    order = setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote.json()["data"]["id"],
            "idempotency_key": "phase10-order",
        },
        format="json",
    )
    assert order.status_code == 201, order.json()
    seller_clients = {}
    for seller in setup["sellers"]:
        client = APIClient()
        client.force_authenticate(seller)
        seller_clients[seller.id] = client
    return {
        **setup,
        "provider": provider,
        "order_id": order.json()["data"]["id"],
        "seller_orders": list(SellerOrder.objects.order_by("created_at")),
        "seller_clients": seller_clients,
    }


def pack_and_ship(setup, index=0, key=None):
    seller_order = setup["seller_orders"][index]
    client = setup["seller_clients"][seller_order.seller_id]
    packed = client.post(
        f"/api/v1/seller/orders/{seller_order.id}/pack/",
        {},
        format="json",
    )
    assert packed.status_code == 200, packed.json()
    response = client.post(
        "/api/v1/seller/shipments/",
        {
            "seller_order": str(seller_order.id),
            "idempotency_key": key or f"shipment-{index}",
        },
        format="json",
    )
    return response


def add_fallback_provider(code="phase10-fallback", fail=False):
    provider = ShippingProvider.objects.create(
        name=f"Fallback {code}",
        code=code,
        adapter_code="manual",
        configuration={
            "base_rate": "12.00",
            "per_kg_rate": "4.00",
            "estimated_days": 4,
            "fail_shipment_creation": fail,
        },
        priority=200,
        supports_cod=True,
        fallback_enabled=True,
        webhook_secret_env_var="PHASE10_SHIPPING_WEBHOOK_SECRET",
    )
    ShippingServiceArea.objects.create(
        provider=provider,
        country_code="IN",
        state="rajasthan",
        city="udaipur",
        postal_code="313001",
        supports_cod=True,
        maximum_weight="10.000",
    )
    return provider


def shipping_webhook(client, provider, payload, event_id, secret=WEBHOOK_SECRET):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(
        secret.encode(),
        raw,
        hashlib.sha256,
    ).hexdigest()
    return client.post(
        f"/api/v1/shipping/webhooks/{provider.code}/",
        data=raw,
        content_type="application/json",
        HTTP_X_SHIPPING_SIGNATURE=signature,
        HTTP_X_SHIPPING_EVENT_ID=event_id,
    )


def test_each_seller_order_gets_idempotent_separate_shipment(shipment_setup):
    first = pack_and_ship(shipment_setup, 0)
    first_client = shipment_setup["seller_clients"][
        shipment_setup["seller_orders"][0].seller_id
    ]
    repeated = first_client.post(
        "/api/v1/seller/shipments/",
        {
            "seller_order": str(shipment_setup["seller_orders"][0].id),
            "idempotency_key": "shipment-0",
        },
        format="json",
    )
    second = pack_and_ship(shipment_setup, 1)

    assert first.status_code == 201, first.json()
    assert repeated.status_code == 200
    assert second.status_code == 201, second.json()
    assert Shipment.objects.count() == 2
    assert first.json()["data"]["id"] == repeated.json()["data"]["id"]
    label_url = first.json()["data"]["label_url"]
    assert label_url.endswith("/download.pdf/")
    label = first_client.get(label_url.replace("/api/backend/", "/api/v1/"))
    assert label.status_code == 200
    assert label.content.startswith(b"%PDF-")
    assert first.json()["data"]["tracking_number"].startswith("AXTRK")
    assert ShipmentTrackingEvent.objects.count() == 2
    assert not SellerOrder.objects.exclude(status=OrderStatus.READY_FOR_PICKUP).exists()


def test_creation_failure_uses_next_serviceable_provider(shipment_setup):
    shipment_setup["provider"].configuration["fail_shipment_creation"] = True
    shipment_setup["provider"].save(update_fields=("configuration", "updated_at"))
    fallback = add_fallback_provider()

    response = pack_and_ship(shipment_setup, 0, "fallback-shipment")

    assert response.status_code == 201, response.json()
    shipment = Shipment.objects.get()
    assert shipment.provider == fallback
    attempts = ShippingProviderAttempt.objects.filter(
        shipment=shipment,
        kind=ShippingProviderAttempt.Kind.SHIPMENT_CREATE,
    )
    assert attempts.filter(
        provider=shipment_setup["provider"],
        outcome=ShippingProviderAttempt.Outcome.ERROR,
    ).exists()
    assert attempts.filter(
        provider=fallback,
        outcome=ShippingProviderAttempt.Outcome.CREATED,
    ).exists()


def test_tracking_refresh_updates_seller_order_history(shipment_setup):
    response = pack_and_ship(shipment_setup, 0)
    assert response.status_code == 201
    shipment = Shipment.objects.get()
    provider = shipment.provider
    provider.configuration["tracking_status"] = "in_transit"
    provider.save(update_fields=("configuration", "updated_at"))

    seller_client = shipment_setup["seller_clients"][shipment.seller_order.seller_id]
    refreshed = seller_client.post(
        f"/api/v1/seller/shipments/{shipment.id}/refresh-tracking/",
        {},
        format="json",
    )

    assert refreshed.status_code == 200, refreshed.json()
    shipment.refresh_from_db()
    shipment.seller_order.refresh_from_db()
    assert shipment.status == Shipment.Status.IN_TRANSIT
    assert shipment.seller_order.status == OrderStatus.IN_TRANSIT
    assert shipment.seller_order.status_history.filter(
        status=OrderStatus.IN_TRANSIT
    ).exists()


def test_signed_tracking_webhook_is_duplicate_safe(shipment_setup):
    response = pack_and_ship(shipment_setup, 0)
    assert response.status_code == 201
    shipment = Shipment.objects.get()
    payload = {
        "event": "shipment.updated",
        "shipment": {
            "provider_shipment_id": shipment.provider_shipment_id,
            "tracking_number": shipment.tracking_number,
            "event_id": "carrier-tracking-event-1",
            "status": "out_for_delivery",
            "occurred_at": (timezone.now() + timedelta(minutes=2)).isoformat(),
            "location": "Udaipur hub",
            "description": "Out for delivery",
        },
    }

    first = shipping_webhook(
        shipment_setup["client"],
        shipment.provider,
        payload,
        "shipping-webhook-1",
    )
    duplicate = shipping_webhook(
        shipment_setup["client"],
        shipment.provider,
        payload,
        "shipping-webhook-1",
    )
    stale_payload = {
        "event": "shipment.updated",
        "shipment": {
            "provider_shipment_id": shipment.provider_shipment_id,
            "tracking_number": shipment.tracking_number,
            "event_id": "carrier-tracking-event-stale",
            "status": "in_transit",
            "occurred_at": (timezone.now() + timedelta(minutes=1)).isoformat(),
            "description": "Delayed older event",
        },
    }
    stale = shipping_webhook(
        shipment_setup["client"],
        shipment.provider,
        stale_payload,
        "shipping-webhook-stale",
    )

    assert first.status_code == 200, first.json()
    assert duplicate.status_code == 200
    assert stale.status_code == 200
    assert first.json()["data"]["created"] is True
    assert duplicate.json()["data"]["created"] is False
    assert ShippingWebhookEvent.objects.count() == 2
    assert (
        ShipmentTrackingEvent.objects.filter(
            provider_event_id="carrier-tracking-event-1"
        ).count()
        == 1
    )
    assert (
        ShipmentTrackingEvent.objects.filter(
            provider_event_id="carrier-tracking-event-stale"
        ).count()
        == 1
    )
    shipment.refresh_from_db()
    shipment.seller_order.refresh_from_db()
    assert shipment.status == Shipment.Status.OUT_FOR_DELIVERY
    assert shipment.seller_order.status == OrderStatus.OUT_FOR_DELIVERY


def test_invalid_shipping_webhook_signature_creates_no_event(shipment_setup):
    response = pack_and_ship(shipment_setup, 0)
    assert response.status_code == 201
    shipment = Shipment.objects.get()
    payload = {
        "event": "shipment.updated",
        "shipment": {
            "provider_shipment_id": shipment.provider_shipment_id,
            "status": "delivered",
        },
    }

    forged = shipping_webhook(
        shipment_setup["client"],
        shipment.provider,
        payload,
        "forged-shipping-event",
        secret="wrong-secret",
    )

    assert forged.status_code == 403
    assert ShippingWebhookEvent.objects.count() == 0
    shipment.refresh_from_db()
    assert shipment.status == Shipment.Status.LABEL_READY


def test_pre_pickup_shipment_can_be_cancelled(shipment_setup):
    pack_and_ship(shipment_setup, 0)
    shipment = Shipment.objects.get()

    seller_client = shipment_setup["seller_clients"][shipment.seller_order.seller_id]
    cancelled = seller_client.post(
        f"/api/v1/seller/shipments/{shipment.id}/cancel/",
        {},
        format="json",
    )

    assert cancelled.status_code == 200, cancelled.json()
    shipment.refresh_from_db()
    shipment.seller_order.refresh_from_db()
    assert shipment.status == Shipment.Status.CANCELLED
    assert shipment.seller_order.status == OrderStatus.PACKED
    assert shipment.cancelled_at is not None

    replacement = seller_client.post(
        "/api/v1/seller/shipments/",
        {
            "seller_order": str(shipment.seller_order_id),
            "idempotency_key": "replacement-shipment",
        },
        format="json",
    )
    assert replacement.status_code == 201, replacement.json()
    assert Shipment.objects.count() == 2


def test_customer_can_only_read_owned_shipments(shipment_setup):
    response = pack_and_ship(shipment_setup, 0)
    shipment_id = response.json()["data"]["id"]
    other_customer = User.objects.create_user(
        email="other-shipment-customer@example.com",
        password="Strong-test-password-123",
    )
    other_customer.groups.add(Group.objects.get(name="customer"))
    other_client = APIClient()
    other_client.force_authenticate(other_customer)

    owned = shipment_setup["client"].get("/api/v1/shipping/shipments/")
    hidden = other_client.get(f"/api/v1/shipping/shipments/{shipment_id}/")

    assert owned.status_code == 200
    assert owned.json()["data"]["count"] == 1
    assert hidden.status_code == 404


def test_admin_can_reselect_provider_after_all_creation_attempts_fail(
    shipment_setup,
):
    shipment_setup["provider"].configuration["fail_shipment_creation"] = True
    shipment_setup["provider"].save(update_fields=("configuration", "updated_at"))
    add_fallback_provider("failing-fallback", fail=True)
    failed = pack_and_ship(shipment_setup, 0, "failed-shipment")
    assert failed.status_code == 503
    shipment = Shipment.objects.get()
    assert shipment.status == Shipment.Status.FAILED
    healthy = add_fallback_provider("admin-selected-provider")
    admin_user = User.objects.create_user(
        email="shipment-admin@example.com",
        password="Strong-test-password-123",
    )
    admin_user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    admin_client = APIClient()
    admin_client.force_authenticate(admin_user)

    overridden = admin_client.post(
        f"/api/v1/admin/shipping/shipments/{shipment.id}/reselect/",
        {
            "provider": str(healthy.id),
            "reason": "Verified carrier recovery",
        },
        format="json",
    )

    assert overridden.status_code == 200, overridden.json()
    shipment.refresh_from_db()
    assert shipment.provider == healthy
    assert shipment.status == Shipment.Status.LABEL_READY
    assert shipment.selection_reason.startswith("admin_override:")
