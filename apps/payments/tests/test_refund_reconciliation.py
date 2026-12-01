from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.marketplace.tests.test_paid_revisions import paid as paid_fixture
from apps.payments.models import Payment, Refund
from apps.payments.services.processor import (
    PaymentConflict,
    PaymentGatewayUnavailable,
    create_refund,
)

paid = paid_fixture
pytestmark = pytest.mark.django_db


def test_refund_key_binds_amount_reason_and_reference(paid):
    payment = Payment.objects.get(order=paid["order"])
    refund = Refund.objects.create(
        payment=payment,
        amount=10,
        currency=payment.currency,
        reason="Original request",
        idempotency_key="bound-refund",
        manual_reference="BANK-1",
    )
    request = dict(
        payment_id=payment.pk,
        amount=Decimal("10.00"),
        reason="Original request",
        idempotency_key="bound-refund",
        actor=paid["customer"],
        manual_reference="BANK-1",
    )
    assert create_refund(**request) == (refund, False)
    for field, value in (
        ("amount", Decimal("11")),
        ("reason", "Changed"),
        ("manual_reference", "BANK-2"),
    ):
        with pytest.raises(PaymentConflict):
            create_refund(**{**request, field: value})


@pytest.mark.parametrize("outcome", ["timeout", "wrong_amount"])
def test_uncertain_refund_stays_reserved_and_never_replays(paid, monkeypatch, outcome):
    payment = Payment.objects.get(order=paid["order"])
    calls = []

    def uncertain(provider, payment, refund):
        calls.append(refund.pk)
        if outcome == "timeout":
            raise TimeoutError("Transport outcome unknown")
        return SimpleNamespace(amount=refund.amount + 1, currency=refund.currency)

    monkeypatch.setattr(
        "apps.payments.services.processor._adapter",
        lambda provider: SimpleNamespace(create_refund=uncertain),
    )
    request = dict(
        payment_id=payment.pk,
        amount=payment.amount,
        reason="Requested refund",
        idempotency_key="uncertain-refund",
        actor=paid["customer"],
        manual_reference="TEST-REF",
    )
    with pytest.raises(PaymentGatewayUnavailable):
        create_refund(**request)
    refund = Refund.objects.get(idempotency_key="uncertain-refund")
    assert refund.status == "pending"
    assert create_refund(**request)[0].pk == refund.pk
    with pytest.raises(PaymentConflict):
        create_refund(**{**request, "idempotency_key": "another-refund"})
    assert len(calls) == 1
    payment.refresh_from_db()
    assert payment.refunded_amount == 0


def test_paid_revision_keeps_uncertain_refund_for_verified_recovery(paid, monkeypatch):
    from apps.marketplace.models import PaidOrderRevision
    from apps.marketplace.tests.test_paid_revisions import request_change
    from apps.payments.services.processor import complete_refund

    assert request_change(paid).status_code == 202
    row = PaidOrderRevision.objects.get()

    def timeout(*args):
        raise TimeoutError("Unknown provider outcome")

    monkeypatch.setattr(
        "apps.payments.services.processor._adapter",
        lambda provider: SimpleNamespace(create_refund=timeout),
    )
    url = f"/api/v1/admin/marketplace/paid-revisions/{row.pk}/review/"
    response = paid["admin"].post(
        url,
        {
            "action": "refund",
            "note": "Approve requested change",
            "manual_reference": "TEST-ONLY",
        },
        format="json",
    )
    assert response.status_code == 400
    row.refresh_from_db()
    assert row.status == "manual_review" and row.refund_id
    assert row.refund.status == "pending"
    # Simulate the existing authenticated provider-webhook confirmation path.
    complete_refund(refund_id=row.refund_id, source_key="verified-test-event")
    response = paid["admin"].post(
        url, {"action": "finalize", "note": "Verified refund completed"}, format="json"
    )
    assert response.status_code == 200, response.data
    row.refresh_from_db()
    assert row.status == "replacement_ready"
    assert Refund.objects.count() == 1
