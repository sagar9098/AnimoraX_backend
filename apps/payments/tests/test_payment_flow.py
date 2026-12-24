import hashlib
import hmac
import json

import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE
from apps.inventory.models import InventoryReservation
from apps.orders.models import Order, OrderStatus, SellerOrder
from apps.orders.tests.factories import build_order_setup

from ..models import (
    Payment,
    PaymentProvider,
    PaymentTransaction,
    PaymentWebhookEvent,
    Refund,
)
from ..providers.base import PaymentProviderError
from ..providers.registry import registry

pytestmark = pytest.mark.django_db

PAYMENT_SECRET = "phase9-payment-secret"
WEBHOOK_SECRET = "phase9-webhook-secret"


@pytest.fixture
def payment_setup(monkeypatch):
    order_setup = build_order_setup()
    monkeypatch.setenv("TEST_PAYMENT_SECRET", PAYMENT_SECRET)
    monkeypatch.setenv("TEST_PAYMENT_WEBHOOK_SECRET", WEBHOOK_SECRET)
    provider = PaymentProvider.objects.create(
        name="Phase 9 manual provider",
        code="phase9-manual",
        adapter_code=PaymentProvider.Adapter.MANUAL,
        key_secret_env_var="TEST_PAYMENT_SECRET",
        webhook_secret_env_var="TEST_PAYMENT_WEBHOOK_SECRET",
        is_default=True,
    )
    quote_response = order_setup["client"].post(
        "/api/v1/checkout/quotes/",
        {
            "address": str(order_setup["address"].id),
            "payment_method": "online",
        },
        format="json",
    )
    assert quote_response.status_code == 201, quote_response.json()
    quote = quote_response.json()["data"]
    order_response = order_setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote["id"],
            "idempotency_key": "phase9-online-order",
        },
        format="json",
    )
    assert order_response.status_code == 201, order_response.json()
    return {
        **order_setup,
        "provider": provider,
        "order": Order.objects.get(pk=order_response.json()["data"]["id"]),
    }


def create_payment(payment_setup, key="phase9-payment"):
    response = payment_setup["client"].post(
        "/api/v1/payments/",
        {
            "order": str(payment_setup["order"].id),
            "idempotency_key": key,
        },
        format="json",
    )
    assert response.status_code in (200, 201), response.json()
    return response


def test_customer_can_select_an_eligible_active_provider(payment_setup):
    alternate = PaymentProvider.objects.create(
        name="Alternate manual gateway",
        code="alternate-manual",
        adapter_code=PaymentProvider.Adapter.MANUAL,
        key_secret_env_var="TEST_PAYMENT_SECRET",
        webhook_secret_env_var="TEST_PAYMENT_WEBHOOK_SECRET",
        configuration={
            "supported_countries": ["IN"],
            "supported_currencies": ["INR"],
        },
    )

    response = payment_setup["client"].post(
        "/api/v1/payments/",
        {
            "order": str(payment_setup["order"].id),
            "idempotency_key": "selected-provider-payment",
            "provider": alternate.code,
        },
        format="json",
    )

    assert response.status_code == 201, response.json()
    assert response.json()["data"]["provider_code"] == alternate.code


def test_country_ineligible_provider_is_rejected_before_payment_creation(
    payment_setup,
):
    stripe = PaymentProvider.objects.create(
        name="US-only Stripe",
        code="stripe-us",
        adapter_code=PaymentProvider.Adapter.STRIPE,
        key_secret_env_var="TEST_PAYMENT_SECRET",
        webhook_secret_env_var="TEST_PAYMENT_WEBHOOK_SECRET",
        configuration={
            "return_url": "https://shop.example.test/orders/{order_id}",
            "supported_countries": ["US"],
            "supported_currencies": ["USD"],
        },
    )

    response = payment_setup["client"].post(
        "/api/v1/payments/",
        {
            "order": str(payment_setup["order"].id),
            "idempotency_key": "country-ineligible-payment",
            "provider": stripe.code,
        },
        format="json",
    )

    assert response.status_code == 400
    assert Payment.objects.count() == 0


def payment_signature(payment, provider_payment_id):
    message = f"{payment.provider_order_id}|{provider_payment_id}".encode()
    return hmac.new(
        PAYMENT_SECRET.encode(),
        message,
        hashlib.sha256,
    ).hexdigest()


def webhook_request(client, provider, payload, event_id, secret=WEBHOOK_SECRET):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(
        secret.encode(),
        raw,
        hashlib.sha256,
    ).hexdigest()
    return client.post(
        f"/api/v1/payments/webhooks/{provider.code}/",
        data=raw,
        content_type="application/json",
        HTTP_X_RAZORPAY_SIGNATURE=signature,
        HTTP_X_RAZORPAY_EVENT_ID=event_id,
    )


def capture_payment(payment_setup, provider_payment_id="manual_payment_1"):
    create_payment(payment_setup)
    payment = Payment.objects.get()
    response = payment_setup["client"].post(
        f"/api/v1/payments/{payment.id}/verify/",
        {
            "provider_payment_id": provider_payment_id,
            "signature": payment_signature(payment, provider_payment_id),
        },
        format="json",
    )
    assert response.status_code == 200, response.json()
    payment.refresh_from_db()
    return payment


def test_payment_creation_and_verification_are_idempotent(payment_setup):
    first = create_payment(payment_setup)
    repeated = create_payment(payment_setup)
    payment = Payment.objects.get()

    assert first.status_code == 201
    assert repeated.status_code == 200
    assert first.json()["data"]["id"] == repeated.json()["data"]["id"]
    assert payment.status == Payment.Status.CREATED
    assert payment.amount == payment_setup["order"].grand_total
    assert (
        PaymentTransaction.objects.filter(
            transaction_type=PaymentTransaction.Type.CREATE
        ).count()
        == 1
    )

    provider_payment_id = "manual_payment_verified"
    payload = {
        "provider_payment_id": provider_payment_id,
        "signature": payment_signature(payment, provider_payment_id),
    }
    verified = payment_setup["client"].post(
        f"/api/v1/payments/{payment.id}/verify/",
        payload,
        format="json",
    )
    duplicate = payment_setup["client"].post(
        f"/api/v1/payments/{payment.id}/verify/",
        payload,
        format="json",
    )

    assert verified.status_code == 200
    assert duplicate.status_code == 200
    payment.refresh_from_db()
    payment_setup["order"].refresh_from_db()
    assert payment.status == Payment.Status.CAPTURED
    assert payment_setup["order"].status == OrderStatus.CONFIRMED
    assert not SellerOrder.objects.exclude(status=OrderStatus.CONFIRMED).exists()
    assert not InventoryReservation.objects.exclude(
        status=InventoryReservation.Status.CONSUMED
    ).exists()
    assert (
        PaymentTransaction.objects.filter(
            transaction_type=PaymentTransaction.Type.VERIFY
        ).count()
        == 1
    )


def test_invalid_frontend_signature_cannot_confirm_payment(payment_setup):
    create_payment(payment_setup)
    payment = Payment.objects.get()

    response = payment_setup["client"].post(
        f"/api/v1/payments/{payment.id}/verify/",
        {
            "provider_payment_id": "forged-payment",
            "signature": "0" * 64,
        },
        format="json",
    )

    assert response.status_code == 400
    payment.refresh_from_db()
    payment_setup["order"].refresh_from_db()
    assert payment.status == Payment.Status.CREATED
    assert payment_setup["order"].status == OrderStatus.PAYMENT_PENDING
    assert not InventoryReservation.objects.exclude(
        status=InventoryReservation.Status.ACTIVE
    ).exists()


def test_signed_capture_webhook_is_duplicate_safe(payment_setup):
    create_payment(payment_setup)
    payment = Payment.objects.get()
    payload = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "webhook_payment_1",
                    "order_id": payment.provider_order_id,
                    "amount": 31000,
                    "currency": "INR",
                    "status": "captured",
                }
            }
        },
    }

    first = webhook_request(
        payment_setup["client"],
        payment_setup["provider"],
        payload,
        "payment-captured-event-1",
    )
    duplicate = webhook_request(
        payment_setup["client"],
        payment_setup["provider"],
        payload,
        "payment-captured-event-1",
    )

    assert first.status_code == 200, first.json()
    assert duplicate.status_code == 200
    assert first.json()["data"]["created"] is True
    assert duplicate.json()["data"]["created"] is False
    assert PaymentWebhookEvent.objects.count() == 1
    payment.refresh_from_db()
    assert payment.status == Payment.Status.CAPTURED
    assert (
        PaymentTransaction.objects.filter(
            transaction_type=PaymentTransaction.Type.VERIFY
        ).count()
        == 1
    )


def test_invalid_webhook_signature_is_rejected_without_event(payment_setup):
    create_payment(payment_setup)
    payment = Payment.objects.get()
    payload = {
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": "forged-webhook-payment",
                    "order_id": payment.provider_order_id,
                }
            }
        },
    }

    response = webhook_request(
        payment_setup["client"],
        payment_setup["provider"],
        payload,
        "forged-event",
        secret="wrong-secret",
    )

    assert response.status_code == 403
    assert PaymentWebhookEvent.objects.count() == 0
    payment.refresh_from_db()
    assert payment.status == Payment.Status.CREATED


def test_failed_payment_releases_stock_and_retry_reserves_again(payment_setup):
    create_payment(payment_setup)
    payment = Payment.objects.get()
    original_provider_order = payment.provider_order_id
    failed_payload = {
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": "failed-payment-1",
                    "order_id": payment.provider_order_id,
                }
            }
        },
    }
    failed = webhook_request(
        payment_setup["client"],
        payment_setup["provider"],
        failed_payload,
        "payment-failed-event-1",
    )

    assert failed.status_code == 200, failed.json()
    payment.refresh_from_db()
    payment_setup["order"].refresh_from_db()
    assert payment.status == Payment.Status.FAILED
    assert payment_setup["order"].status == OrderStatus.PAYMENT_FAILED
    assert not InventoryReservation.objects.exclude(
        status=InventoryReservation.Status.RELEASED
    ).exists()
    for inventory in payment_setup["inventories"]:
        inventory.refresh_from_db()
        assert inventory.reserved_quantity == 0

    retry_payload = {"idempotency_key": "payment-retry-1"}
    retried = payment_setup["client"].post(
        f"/api/v1/payments/{payment.id}/retry/",
        retry_payload,
        format="json",
    )
    duplicate = payment_setup["client"].post(
        f"/api/v1/payments/{payment.id}/retry/",
        retry_payload,
        format="json",
    )

    assert retried.status_code == 201, retried.json()
    assert duplicate.status_code == 200
    payment.refresh_from_db()
    payment_setup["order"].refresh_from_db()
    assert payment.status == Payment.Status.CREATED
    assert payment.attempt_count == 2
    assert payment.provider_order_id != original_provider_order
    assert payment_setup["order"].status == OrderStatus.PAYMENT_PENDING
    active = InventoryReservation.objects.filter(
        status=InventoryReservation.Status.ACTIVE
    )
    assert active.count() == 2
    for inventory, expected in zip(
        payment_setup["inventories"],
        (2, 1),
        strict=True,
    ):
        inventory.refresh_from_db()
        assert inventory.reserved_quantity == expected


def test_admin_partial_and_full_refunds_are_idempotent(payment_setup):
    payment = capture_payment(payment_setup)
    admin_user = User.objects.create_user(
        email="phase9-admin@example.com",
        password="Strong-test-password-123",
    )
    admin_user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    admin_client = APIClient()
    admin_client.force_authenticate(admin_user)

    partial_payload = {
        "payment": str(payment.id),
        "amount": "100.00",
        "reason": "Verified partial refund",
        "idempotency_key": "refund-partial-1",
    }
    partial = admin_client.post(
        "/api/v1/admin/payments/refunds/",
        partial_payload,
        format="json",
    )
    repeated = admin_client.post(
        "/api/v1/admin/payments/refunds/",
        partial_payload,
        format="json",
    )

    assert partial.status_code == 201, partial.json()
    assert repeated.status_code == 200
    assert Refund.objects.count() == 1
    payment.refresh_from_db()
    payment_setup["order"].refresh_from_db()
    assert payment.status == Payment.Status.PARTIALLY_REFUNDED
    assert payment.refunded_amount == 100
    assert payment_setup["order"].status == OrderStatus.PARTIALLY_REFUNDED

    full = admin_client.post(
        "/api/v1/admin/payments/refunds/",
        {
            "payment": str(payment.id),
            "amount": "210.00",
            "reason": "Refund remaining balance",
            "idempotency_key": "refund-final-1",
        },
        format="json",
    )

    assert full.status_code == 201, full.json()
    payment.refresh_from_db()
    payment_setup["order"].refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED
    assert payment.refunded_amount == payment.amount
    assert payment_setup["order"].status == OrderStatus.REFUNDED


def test_gateway_initialization_failure_is_safe_and_releases_stock(
    payment_setup,
    monkeypatch,
):
    adapter = registry.get(PaymentProvider.Adapter.MANUAL)

    def fail_create_order(provider, payment):
        raise PaymentProviderError("provider_unavailable")

    monkeypatch.setattr(adapter, "create_order", fail_create_order)

    response = payment_setup["client"].post(
        "/api/v1/payments/",
        {
            "order": str(payment_setup["order"].id),
            "idempotency_key": "failed-provider-create",
        },
        format="json",
    )

    assert response.status_code == 503
    payment = Payment.objects.get()
    payment_setup["order"].refresh_from_db()
    assert payment.status == Payment.Status.FAILED
    assert payment.failure_code == "provider_unavailable"
    assert payment_setup["order"].status == OrderStatus.PAYMENT_FAILED
    assert not InventoryReservation.objects.exclude(
        status=InventoryReservation.Status.RELEASED
    ).exists()


def test_pending_refund_reserves_refundable_balance(payment_setup):
    payment = capture_payment(payment_setup)
    Refund.objects.create(
        payment=payment,
        idempotency_key="pending-refund-reservation",
        amount="200.00",
        currency=payment.currency,
    )
    admin_user = User.objects.create_user(
        email="pending-refund-admin@example.com",
        password="Strong-test-password-123",
    )
    admin_user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    client = APIClient()
    client.force_authenticate(admin_user)

    response = client.post(
        "/api/v1/admin/payments/refunds/",
        {
            "payment": str(payment.id),
            "amount": "150.00",
            "reason": "Would exceed pending refund balance",
            "idempotency_key": "overlapping-refund",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Refund.objects.count() == 1


def test_admin_provider_api_rejects_inline_credentials_and_switches_default(
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_PAYMENT_SECRET", "test-admin-payment-secret")
    monkeypatch.setenv("ADMIN_PAYMENT_WEBHOOK_SECRET", "test-admin-webhook-secret")
    admin_user = User.objects.create_user(
        email="payment-provider-admin@example.com",
        password="Strong-test-password-123",
    )
    admin_user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    client = APIClient()
    client.force_authenticate(admin_user)
    payload = {
        "name": "Admin payment provider",
        "code": "admin-payment-provider",
        "adapter_code": "manual",
        "key_secret_env_var": "ADMIN_PAYMENT_SECRET",
        "webhook_secret_env_var": "ADMIN_PAYMENT_WEBHOOK_SECRET",
        "configuration": {},
        "is_active": True,
    }

    unsafe = client.post(
        "/api/v1/admin/payments/providers/",
        {
            **payload,
            "code": "unsafe-payment-provider",
            "configuration": {"api_key": "must-not-be-stored"},
        },
        format="json",
    )
    first = client.post(
        "/api/v1/admin/payments/providers/",
        payload,
        format="json",
    )
    second = client.post(
        "/api/v1/admin/payments/providers/",
        {
            **payload,
            "name": "Replacement provider",
            "code": "replacement-payment-provider",
            "is_default": True,
        },
        format="json",
    )

    assert unsafe.status_code == 400
    assert first.status_code == 201, first.json()
    assert second.status_code == 201, second.json()
    assert PaymentProvider.objects.count() == 2
    assert PaymentProvider.objects.filter(is_default=True).count() == 1
    assert PaymentProvider.objects.get(code="replacement-payment-provider").is_default
