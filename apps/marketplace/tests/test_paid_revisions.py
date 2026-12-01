import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.checkout.services.quote import create_checkout_quote
from apps.marketplace.models import OrderRevision, PaidOrderRevision
from apps.orders.services.creation import create_order_from_quote
from apps.orders.tests.factories import build_order_setup
from apps.payments.models import Payment, PaymentProvider, Refund

pytestmark = pytest.mark.django_db


@pytest.fixture
def paid():
    data = build_order_setup()
    quote = create_checkout_quote(
        user=data["customer"],
        cart=data["cart"],
        address=data["address"],
        payment_method="cod",
    )
    order, _ = create_order_from_quote(
        user=data["customer"],
        quote_id=quote.pk,
        idempotency_key="paid-revision-original",
    )
    order.payment_method = "online"
    order.save(update_fields=("payment_method",))
    provider = PaymentProvider.objects.create(
        name="Internal test cash",
        code="revision-cash",
        adapter_code="internal_cash",
        is_active=False,
        key_secret_env_var="TEST_CASH_NOT_EXTERNAL",
        webhook_secret_env_var="TEST_CASH_NOT_EXTERNAL",
    )
    Payment.objects.create(
        order=order,
        provider=provider,
        status="captured",
        amount=order.grand_total,
        currency=order.currency,
        idempotency_key="revision-capture",
    )
    data["order"] = order
    admin = User.objects.create_superuser(
        email="paid-revision-admin@example.com", password="test-password"
    )
    data["admin"] = APIClient()
    data["admin"].force_authenticate(admin)
    return data


def request_change(data):
    item = data["order"].seller_orders.first().items.first()
    return data["client"].post(
        "/api/v1/marketplace/paid-revisions/",
        {
            "original_order": str(data["order"].pk),
            "items": [{"order_item": str(item.pk), "quantity": "1"}],
            "reason": "Change quantity before dispatch",
            "idempotency_key": "paid-revision-one",
            "refund_and_repurchase_consent": True,
        },
        format="json",
    )


def test_paid_revision_refunds_once_restores_stock_and_requires_new_payment(paid):
    response = request_change(paid)
    assert response.status_code == 202, response.data
    repeated = request_change(paid)
    assert repeated.status_code == 202, repeated.data
    row = PaidOrderRevision.objects.get()
    paid["order"].refresh_from_db()
    assert paid["order"].status == "revision_pending"
    url = f"/api/v1/admin/marketplace/paid-revisions/{row.pk}/review/"
    assert (
        paid["client"]
        .post(url, {"action": "refund", "note": "unauthorized"}, format="json")
        .status_code
        == 403
    )
    result = paid["admin"].post(
        url,
        {
            "action": "refund",
            "note": "Refund confirmed",
            "manual_reference": "TEST-REFUND-ONLY",
        },
        format="json",
    )
    assert result.status_code == 200, result.data
    row.refresh_from_db()
    assert row.status == "replacement_ready"
    assert row.refund.status == "processed"
    payment = Payment.objects.get(order=paid["order"])
    assert payment.status == "refunded" and payment.refunded_amount == payment.amount
    replacement = row.revision.replacement_order
    assert (
        replacement.status == "payment_pending"
        and replacement.payment_method == "online"
    )
    assert not Payment.objects.filter(order=replacement).exists()
    assert (
        paid["admin"]
        .post(
            url,
            {
                "action": "refund",
                "note": "Repeat",
                "manual_reference": "TEST-REFUND-ONLY",
            },
            format="json",
        )
        .status_code
        == 200
    )
    assert Refund.objects.count() == 1 and OrderRevision.objects.count() == 1


def test_paid_revision_rejection_releases_hold_without_money_movement(paid):
    response = request_change(paid)
    assert response.status_code == 202
    row = PaidOrderRevision.objects.get()
    result = paid["admin"].post(
        f"/api/v1/admin/marketplace/paid-revisions/{row.pk}/review/",
        {"action": "reject", "note": "Customer cancelled the change"},
        format="json",
    )
    assert result.status_code == 200
    paid["order"].refresh_from_db()
    assert paid["order"].status == "confirmed"
    assert Payment.objects.get(order=paid["order"]).status == "captured"
    assert not Refund.objects.exists()
