import pytest

from apps.checkout.services.quote import create_checkout_quote
from apps.marketplace.models import OrderRevision
from apps.orders.services.creation import create_order_from_quote
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


def test_order_revision_restores_stock_and_preserves_original():
    data = build_order_setup()
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    original, _ = create_order_from_quote(
        user=data["customer"],
        quote_id=quote.pk,
        idempotency_key="original-revision-test",
    )
    item = original.seller_orders.first().items.first()
    original_total = original.grand_total
    client = data["client"]
    url = f"/api/v1/marketplace/orders/{original.pk}/revisions/"
    payload = {
        "items": [{"order_item": str(item.pk), "quantity": "1"}],
        "reason": "Only need one item",
        "idempotency_key": "revise-one",
    }
    response = client.post(url, payload, format="json")
    assert response.status_code == 201, response.data
    repeated = client.post(url, payload, format="json")
    assert repeated.status_code == 201
    original.refresh_from_db()
    assert original.status == "cancelled" and original.grand_total == original_total
    revision = OrderRevision.objects.get(original_order=original)
    assert revision.replacement_order.pk == response.data["data"]["replacement_order"]
    assert revision.snapshot["grand_total"] == str(original_total)
    assert revision.replacement_order.seller_orders.first().items.get().quantity == 1
    assert OrderRevision.objects.count() == 1
    assert original.seller_orders.first().items.get().quantity == item.quantity


def test_order_revision_failure_rolls_back_cancellation():
    data = build_order_setup()
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    original, _ = create_order_from_quote(
        user=data["customer"], quote_id=quote.pk, idempotency_key="revision-rollback"
    )
    item = original.seller_orders.first().items.first()
    response = data["client"].post(
        f"/api/v1/marketplace/orders/{original.pk}/revisions/",
        {
            "items": [{"order_item": str(item.pk), "quantity": "999999"}],
            "reason": "Wrong quantity",
            "idempotency_key": "too-many",
        },
        format="json",
    )
    assert response.status_code == 400, response.data
    original.refresh_from_db()
    assert original.status == "confirmed"
    assert not OrderRevision.objects.exists()
