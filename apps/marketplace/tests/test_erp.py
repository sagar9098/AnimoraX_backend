import pytest
from django.contrib.auth.hashers import check_password
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.checkout.services.quote import create_checkout_quote
from apps.marketplace.erp import (
    dispatch_erp_webhooks,
    enqueue_order_event,
    validate_webhook_url,
)
from apps.marketplace.models import ERPConnection, ERPWebhookDelivery
from apps.orders.services.creation import create_order_from_quote
from apps.orders.tests.factories import build_order_setup

pytestmark = pytest.mark.django_db


def test_erp_token_is_hashed_scoped_rotatable_and_revocable():
    admin = User.objects.create_superuser(
        email="erp-admin@example.com", password="test-password"
    )
    client = APIClient()
    client.force_authenticate(admin)
    response = client.post(
        "/api/v1/admin/marketplace/erp-connections/",
        {"name": "Warehouse ERP", "scopes": ["products:read"]},
        format="json",
    )
    assert response.status_code == 201, response.data
    data = response.data["data"]
    connection = ERPConnection.objects.get(pk=data["id"])
    assert check_password(data["token"], connection.token_hash)
    listing = client.get("/api/v1/admin/marketplace/erp-connections/").data["data"][
        "results"
    ][0]
    assert "token" not in listing and "token_hash" not in listing
    erp = APIClient()
    erp.credentials(HTTP_AUTHORIZATION="Bearer " + data["token"])
    assert erp.get("/api/v1/erp/products/").status_code == 200
    assert erp.get("/api/v1/erp/orders/").status_code == 403
    rotated = client.post(
        f"/api/v1/admin/marketplace/erp-connections/{connection.pk}/rotate/",
        {},
        format="json",
    )
    assert rotated.status_code == 200
    assert erp.get("/api/v1/erp/products/").status_code == 401
    erp.credentials(HTTP_AUTHORIZATION="Bearer " + rotated.data["data"]["token"])
    connection.is_active = False
    connection.save()
    assert erp.get("/api/v1/erp/products/").status_code == 401


def test_erp_rejects_private_destinations_and_queues_once(monkeypatch):
    monkeypatch.setattr(
        "apps.marketplace.erp.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))],
    )
    for url in (
        "https://private.example/hook",
        "http://example.com/hook",
        "https://user:pass@example.com/hook",
    ):
        with pytest.raises(ValidationError):
            validate_webhook_url(url)
    data = build_order_setup()
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    order, _ = create_order_from_quote(
        user=data["customer"], quote_id=quote.pk, idempotency_key="erp-order"
    )
    ERPConnection.objects.create(
        name="ERP",
        key_prefix="queue-test",
        token_hash="unused",
        scopes=["orders:webhook"],
        webhook_url="https://private.example/hook",
        webhook_secret_env_var="ERP_TEST_SIGNING_KEY",
        created_by=data["customer"],
    )
    enqueue_order_event(order.pk)
    enqueue_order_event(order.pk)
    assert ERPWebhookDelivery.objects.count() == 1
    assert dispatch_erp_webhooks(1) == 0
    event = ERPWebhookDelivery.objects.get()
    assert event.status == "failed" and event.attempts == 1
    assert "token" not in str(event.payload)
