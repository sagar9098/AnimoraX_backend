from datetime import timedelta

import pytest
from django.utils import timezone

from apps.orders.models import OrderStatus
from apps.shipping.models import Shipment
from apps.shipping.services.shipments import apply_tracking_event
from apps.shipping.tests.test_shipment_flow import pack_and_ship, shipment_setup  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def shipment_fixture(request):
    return request.getfixturevalue("shipment_setup")


def ready_shipment(setup):
    response = pack_and_ship(setup)
    assert response.status_code == 201, response.json()
    shipment = Shipment.objects.get(pk=response.json()["data"]["id"])
    shipment.delivery_verification_required = True
    shipment.status = Shipment.Status.OUT_FOR_DELIVERY
    shipment.save()
    return shipment


def test_delivery_code_is_customer_only_and_completion_is_idempotent(shipment_fixture):
    setup = shipment_fixture
    shipment = ready_shipment(setup)
    seller = setup["seller_clients"][shipment.seller_order.seller_id]
    other_seller = next(
        client
        for key, client in setup["seller_clients"].items()
        if key != shipment.seller_order.seller_id
    )
    customer_url = f"/api/v1/shipping/shipments/{shipment.id}/delivery-code/"
    verify_url = f"/api/v1/seller/shipments/{shipment.id}/verify-delivery/"
    assert seller.post(customer_url, {}, format="json").status_code in (403, 404)
    result = setup["client"].post(customer_url, {}, format="json")
    assert result.status_code == 200, result.json()
    code = result.json()["data"]["code"]
    assert len(code) == 6 and result["Cache-Control"] == "no-store"
    shipment.refresh_from_db()
    assert shipment.delivery_code_hash != code
    assert setup["client"].post(customer_url, {}, format="json").status_code == 400
    assert (
        other_seller.post(verify_url, {"code": code}, format="json").status_code == 404
    )
    assert (
        setup["client"].post(verify_url, {"code": code}, format="json").status_code
        == 403
    )
    response = seller.post(verify_url, {"code": code}, format="json")
    assert response.status_code == 200, response.json()
    assert response.json()["data"]["status"] == "delivered"
    assert "delivery_code_hash" not in response.json()["data"]
    shipment.refresh_from_db()
    shipment.seller_order.refresh_from_db()
    assert shipment.delivery_verified_by_id == shipment.seller_order.seller_id
    assert shipment.delivery_code_hash == ""
    assert shipment.seller_order.status == OrderStatus.DELIVERED
    count = shipment.tracking_events.count()
    assert seller.post(verify_url, {"code": code}, format="json").status_code == 200
    assert shipment.tracking_events.count() == count


def test_wrong_code_limit_persists_and_expired_code_is_rejected(shipment_fixture):
    setup = shipment_fixture
    shipment = ready_shipment(setup)
    customer_url = f"/api/v1/shipping/shipments/{shipment.id}/delivery-code/"
    result = setup["client"].post(customer_url, {}, format="json")
    code = result.json()["data"]["code"]
    seller = setup["seller_clients"][shipment.seller_order.seller_id]
    url = f"/api/v1/seller/shipments/{shipment.id}/verify-delivery/"
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert seller.post(url, {"code": wrong}, format="json").status_code == 400
    shipment.refresh_from_db()
    assert shipment.delivery_code_attempts == 5
    assert seller.post(url, {"code": code}, format="json").status_code == 400
    shipment.delivery_code_issued_at = timezone.now() - timedelta(minutes=2)
    shipment.save()
    assert setup["client"].post(customer_url, {}, format="json").status_code == 400
    shipment.delivery_code_expires_at = timezone.now() - timedelta(seconds=1)
    shipment.save()
    assert seller.post(url, {"code": code}, format="json").status_code == 400
    assert setup["client"].post(customer_url, {}, format="json").status_code == 200


def test_carrier_delivery_cannot_bypass_code_and_code_not_available_early(
    shipment_fixture,
):
    shipment = ready_shipment(shipment_fixture)
    shipment.status = Shipment.Status.IN_TRANSIT
    shipment.save()
    url = f"/api/v1/shipping/shipments/{shipment.id}/delivery-code/"
    assert shipment_fixture["client"].post(url, {}, format="json").status_code == 400
    shipment, event, _ = apply_tracking_event(
        shipment_id=shipment.id,
        status="delivered",
        occurred_at=timezone.now(),
        provider_event_id="carrier-delivered-without-code",
    )
    assert shipment.status == Shipment.Status.OUT_FOR_DELIVERY
    assert event.status == Shipment.Status.OUT_FOR_DELIVERY
    assert shipment.delivery_verified_at is None


def test_new_shipments_require_delivery_verification_by_default(shipment_fixture):
    result = pack_and_ship(shipment_fixture)
    assert result.json()["data"]["delivery_verification_required"] is True
