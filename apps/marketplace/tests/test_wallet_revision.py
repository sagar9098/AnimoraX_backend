from decimal import Decimal

import pytest

from apps.marketplace.models import BusinessSettings, PaidOrderRevision, WalletEntry
from apps.marketplace.tests.test_paid_revisions import paid as paid_fixture
from apps.marketplace.wallets import wallet_change
from apps.payments.models import Refund

paid = paid_fixture
pytestmark = pytest.mark.django_db


def request_wallet_change(data, *, increase=False, consent=True, maximum="1000"):
    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    config.wallet_enabled = True
    config.save()
    items = list(data["order"].seller_orders.first().items.all())
    if increase:
        items = [
            item
            for part in data["order"].seller_orders.all()
            for item in part.items.all()
        ]
    quantities = [item.quantity for item in items]
    quantities[0] = quantities[0] + 1 if increase else Decimal("1")
    return data["client"].post(
        "/api/v1/marketplace/paid-revisions/",
        {
            "original_order": str(data["order"].pk),
            "items": [
                {"order_item": str(item.pk), "quantity": str(quantity)}
                for item, quantity in zip(items, quantities, strict=True)
            ],
            "reason": "Change quantity with store credit",
            "idempotency_key": "wallet-revision",
            "settlement_mode": "wallet_difference",
            "refund_and_repurchase_consent": True,
            "wallet_credit_consent": consent,
            "maximum_additional_amount": maximum,
        },
        format="json",
    )


def settle(data, row):
    return data["admin"].post(
        f"/api/v1/admin/marketplace/paid-revisions/{row.pk}/review/",
        {"action": "wallet_settle", "note": "Approve buyer-consented settlement"},
        format="json",
    )


def test_wallet_revision_requires_explicit_consent(paid):
    assert request_wallet_change(paid, consent=False).status_code == 400
    assert not PaidOrderRevision.objects.exists()
    paid["order"].refresh_from_db()
    assert paid["order"].status == "confirmed"


@pytest.mark.parametrize("increase", [False, True])
def test_wallet_revision_settles_net_difference_once(paid, increase, monkeypatch):
    def no_gateway(provider):
        raise AssertionError("Store-credit settlement must not refund the bank/card")

    monkeypatch.setattr("apps.payments.services.processor._adapter", no_gateway)
    wallet_change(
        user=paid["customer"],
        currency=paid["order"].currency,
        amount=1000,
        kind="adjustment",
        reference="test-initial-funds",
        reason="Test funding",
    )
    response = request_wallet_change(paid, increase=increase)
    assert response.status_code == 202, response.data
    row = PaidOrderRevision.objects.get()
    response = settle(paid, row)
    assert response.status_code == 200, response.data
    row.refresh_from_db()
    replacement = row.revision.replacement_order
    assert replacement.status == "confirmed" and replacement.payment_method == "wallet"
    assert replacement.payment.status == "captured"
    assert row.refund.destination == "wallet" and row.refund.status == "processed"
    delta = row.revision.amount_difference
    assert (delta > 0) == increase
    wallet = paid["customer"].wallet_set.get(currency=replacement.currency)
    assert wallet.balance == Decimal("1000") - delta
    assert settle(paid, row).status_code == 200
    assert Refund.objects.count() == 1
    assert (
        WalletEntry.objects.filter(reference=f"paid-wallet-credit-{row.pk}").count()
        == 1
    )


def test_insufficient_difference_rolls_back_credit_refund_and_inventory(paid):
    assert request_wallet_change(paid, increase=True).status_code == 202
    row = PaidOrderRevision.objects.get()
    inventories = [
        stock.__class__.objects.get(pk=stock.pk) for stock in paid["inventories"]
    ]
    before = [stock.on_hand_quantity for stock in inventories]
    response = settle(paid, row)
    assert response.status_code == 400, response.data
    row.refresh_from_db()
    paid["order"].refresh_from_db()
    assert row.status == "requested" and not row.refund_id and not row.revision_id
    assert paid["order"].status == "revision_pending"
    assert not Refund.objects.exists()
    assert not WalletEntry.objects.filter(
        reference=f"paid-wallet-credit-{row.pk}"
    ).exists()
    assert [
        stock.__class__.objects.get(pk=stock.pk).on_hand_quantity
        for stock in inventories
    ] == before


def test_wallet_spending_cap_rolls_back_even_with_sufficient_funds(paid):
    wallet_change(
        user=paid["customer"],
        currency=paid["order"].currency,
        amount=1000,
        kind="adjustment",
        reference="cap-funds",
        reason="Test funding",
    )
    assert request_wallet_change(paid, increase=True, maximum="0").status_code == 202
    row = PaidOrderRevision.objects.get()
    result = settle(paid, row)
    assert result.status_code == 400
    assert not Refund.objects.exists()
    assert (
        paid["customer"].wallet_set.get(currency=paid["order"].currency).balance == 1000
    )
    row.refresh_from_db()
    assert row.status == "requested" and not row.revision_id


def test_replacement_refund_returns_store_credit_once(paid):
    from apps.payments.services.processor import create_refund

    wallet_change(
        user=paid["customer"],
        currency=paid["order"].currency,
        amount=1000,
        kind="adjustment",
        reference="refund-funds",
        reason="Test funding",
    )
    assert request_wallet_change(paid, increase=True).status_code == 202
    row = PaidOrderRevision.objects.get()
    assert settle(paid, row).status_code == 200
    row.refresh_from_db()
    replacement = row.revision.replacement_order
    args = dict(
        payment_id=replacement.payment.pk,
        amount=replacement.grand_total,
        reason="Replacement cancelled",
        idempotency_key="replacement-refund",
        actor=paid["customer"],
    )
    refund, created = create_refund(**args)
    assert created and refund.destination == "wallet" and refund.status == "processed"
    assert create_refund(**args)[1] is False
    assert (
        paid["customer"].wallet_set.get(currency=replacement.currency).balance
        == Decimal(1000) + paid["order"].grand_total
    )
