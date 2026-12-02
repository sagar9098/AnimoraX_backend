from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.billing.models import Invoice
from apps.billing.services import issue_order_invoices
from apps.inventory.models import Inventory
from apps.marketplace.models import OrderReduction
from apps.marketplace.tests.test_paid_revisions import paid as paid_fixture
from apps.payments.models import Refund
from apps.payments.services.processor import complete_refund

paid = paid_fixture
pytestmark = pytest.mark.django_db


def request_reduction(data, increase=False, **changes):
    items = [
        item for part in data["order"].seller_orders.all() for item in part.items.all()
    ]
    target = max(items, key=lambda item: item.quantity)
    payload = {
        "order_id": str(data["order"].pk),
        "reason": "Need one less item before dispatch",
        "idempotency_key": "reduce-existing-order",
        "items": [
            {
                "order_item": str(item.pk),
                "quantity": str(
                    item.quantity + (1 if increase else -1)
                    if item.pk == target.pk
                    else item.quantity
                ),
            }
            for item in items
        ],
    }
    return data["client"].post(
        "/api/v1/marketplace/order-reductions/", {**payload, **changes}, format="json"
    )


def review(data, row, action="approve"):
    return data["admin"].post(
        f"/api/v1/admin/marketplace/order-reductions/{row.pk}/review/",
        {
            "action": action,
            "note": "Approved reduction before fulfilment",
            "manual_reference": "TEST-REDUCE-REFUND",
        },
        format="json",
    )


def test_original_order_and_invoice_history_survive_partial_refund(paid):
    order = paid["order"]
    original_id, original_total = order.pk, order.grand_total
    invoices = issue_order_invoices(order)
    old_numbers = {invoice.number for invoice in invoices}
    before = {
        stock.pk: Inventory.objects.get(pk=stock.pk).on_hand_quantity
        for stock in paid["inventories"]
    }
    result = request_reduction(paid)
    assert result.status_code == 202, result.data
    row = OrderReduction.objects.get()
    assert row.refund_amount > 0
    assert request_reduction(paid).status_code == 202
    result = review(paid, row)
    assert result.status_code == 200, result.data
    row.refresh_from_db()
    order.refresh_from_db()
    assert (
        row.status == "completed"
        and order.pk == original_id
        and order.status == "confirmed"
    )
    assert order.grand_total == original_total - row.refund_amount
    assert order.payment.amount - order.payment.refunded_amount == order.grand_total
    assert order.grand_total == sum(
        part.grand_total for part in order.seller_orders.all()
    )
    assert Decimal(order.pricing_snapshot["subtotal"]) == order.subtotal
    assert {entry["number"] for entry in row.before_snapshot["invoices"]} == old_numbers
    assert not old_numbers.intersection(
        Invoice.objects.filter(order=order).values_list("number", flat=True)
    )
    assert (
        sum(
            Inventory.objects.get(pk=key).on_hand_quantity - value
            for key, value in before.items()
        )
        == 1
    )
    assert review(paid, row).status_code == 200
    assert review(paid, row, "finalize").status_code == 200
    assert Refund.objects.count() == 1


def test_unknown_refund_keeps_hold_and_recovers_without_duplicate(paid, monkeypatch):
    calls = []

    def timeout(*args):
        calls.append(1)
        raise TimeoutError("Unknown provider outcome")

    monkeypatch.setattr(
        "apps.payments.services.processor._adapter",
        lambda provider: SimpleNamespace(create_refund=timeout),
    )
    assert request_reduction(paid).status_code == 202
    row = OrderReduction.objects.get()
    assert review(paid, row).status_code == 400
    row.refresh_from_db()
    assert (
        row.status == "manual_review"
        and row.refund_id
        and row.refund.status == "pending"
    )
    assert review(paid, row, "finalize").status_code == 400
    assert review(paid, row).status_code == 200
    assert len(calls) == 1
    complete_refund(refund_id=row.refund_id, source_key="verified-provider-test-event")
    paid["order"].refresh_from_db()
    assert paid["order"].status == "revision_pending"
    assert review(paid, row, "finalize").status_code == 200
    assert Refund.objects.count() == 1


def test_rejection_restores_order_and_customer_cannot_review(paid):
    assert request_reduction(paid).status_code == 202
    row = OrderReduction.objects.get()
    url = f"/api/v1/admin/marketplace/order-reductions/{row.pk}/review/"
    assert (
        paid["client"]
        .post(url, {"action": "approve", "note": "Try approval"}, format="json")
        .status_code
        == 403
    )
    assert review(paid, row, "reject").status_code == 200
    paid["order"].refresh_from_db()
    assert paid["order"].status == "confirmed" and not Refund.objects.exists()


def test_bad_quantities_do_not_freeze_order(paid):
    item = paid["order"].seller_orders.first().items.first()
    result = request_reduction(
        paid, items=[{"order_item": str(item.pk), "quantity": "999"}]
    )
    assert result.status_code == 400
    paid["order"].refresh_from_db()
    assert paid["order"].status == "confirmed" and not OrderReduction.objects.exists()


def test_in_place_increase_and_split_refunds_preserve_original_capture(
    paid, monkeypatch
):
    from apps.marketplace.models import BusinessSettings
    from apps.marketplace.wallets import wallet_change
    from apps.payments.providers.base import RefundResult
    from apps.payments.services.processor import create_refund, settled_amount

    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    config.wallet_enabled = True
    config.save()
    order = paid["order"]
    original_id, original_amount = order.pk, order.payment.amount
    wallet_change(
        user=paid["customer"],
        currency=order.currency,
        amount=1000,
        kind="adjustment",
        reference="increase-test-funds",
        reason="Verified test funding",
    )
    result = request_reduction(
        paid, increase=True, wallet_extra_consent=True, maximum_additional_amount="1000"
    )
    assert result.status_code == 202, result.data
    row = OrderReduction.objects.get()
    extra = -row.refund_amount
    assert extra > 0
    result = review(paid, row)
    assert result.status_code == 200, result.data
    row.refresh_from_db()
    order.refresh_from_db()
    assert order.pk == original_id and order.status == "confirmed"
    assert order.payment.amount == original_amount
    assert order.grand_total == original_amount + extra == settled_amount(order.payment)
    assert row.wallet_entry.amount == -extra
    assert (
        paid["customer"].wallet_set.get(currency=order.currency).balance == 1000 - extra
    )
    assert review(paid, row).status_code == 200
    calls = []

    def provider_refund(provider, payment, refund):
        calls.append(refund.amount)
        return RefundResult(str(refund.pk), refund.amount, refund.currency, "processed")

    monkeypatch.setattr(
        "apps.payments.services.processor._adapter",
        lambda provider: SimpleNamespace(create_refund=provider_refund),
    )
    first = (extra / 2).quantize(Decimal("0.01"))
    partial, _ = create_refund(
        payment_id=order.payment.pk,
        amount=first,
        reason="Partial return",
        idempotency_key="extra-partial",
        actor=paid["customer"],
    )
    assert partial.wallet_amount == first and not calls
    order.payment.refresh_from_db()
    remaining = settled_amount(order.payment)
    rest, _ = create_refund(
        payment_id=order.payment.pk,
        amount=remaining,
        reason="Remaining return",
        idempotency_key="extra-remaining",
        actor=paid["customer"],
        manual_reference="TEST-REFUND-ONLY",
    )
    assert rest.wallet_amount == extra - first and rest.destination == "split"
    assert calls == [original_amount]
    assert (
        create_refund(
            payment_id=order.payment.pk,
            amount=remaining,
            reason="Remaining return",
            idempotency_key="extra-remaining",
            actor=paid["customer"],
            manual_reference="TEST-REFUND-ONLY",
        )[1]
        is False
    )
    assert paid["customer"].wallet_set.get(currency=order.currency).balance == 1000
    order.payment.refresh_from_db()
    assert (
        order.payment.refunded_amount == original_amount
        and settled_amount(order.payment) == 0
    )


def test_extra_payment_consent_and_insufficient_funds(paid):
    from apps.marketplace.models import BusinessSettings

    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    config.wallet_enabled = True
    config.save()
    assert request_reduction(paid, increase=True).status_code == 400
    assert not OrderReduction.objects.exists()
    assert (
        request_reduction(
            paid,
            increase=True,
            wallet_extra_consent=True,
            maximum_additional_amount="1000",
        ).status_code
        == 202
    )
    row = OrderReduction.objects.get()
    assert review(paid, row).status_code == 400
    row.refresh_from_db()
    assert row.status == "requested" and not row.wallet_entry_id
    assert not Refund.objects.exists()


def test_original_invoice_pdf_is_private(paid):
    invoices = issue_order_invoices(paid["order"])
    assert request_reduction(paid).status_code == 202
    row = OrderReduction.objects.get()
    url = (
        f"/api/v1/marketplace/order-reductions/{row.pk}/original-invoice/"
        f"?invoice={invoices[0].pk}"
    )
    result = paid["client"].get(url)
    assert result.status_code == 200 and result.content.startswith(b"%PDF")
    paid["client"].force_authenticate(paid["sellers"][0])
    assert paid["client"].get(url).status_code == 403


def test_financial_proposal_cannot_change_after_buyer_request(paid):
    assert request_reduction(paid).status_code == 202
    row = OrderReduction.objects.get()
    row.proposed["grand_total"] = "0.01"
    with pytest.raises(TypeError):
        row.save()
    row.refresh_from_db()
    assert row.proposed["grand_total"] != "0.01"


def test_split_refund_webhook_checks_only_bank_portion_and_replays_once(
    paid, monkeypatch
):
    import json

    from apps.marketplace.models import BusinessSettings, WalletEntry
    from apps.marketplace.wallets import wallet_change
    from apps.payments.providers.base import RefundResult
    from apps.payments.services.processor import create_refund
    from apps.payments.services.webhooks import WebhookError, process_webhook

    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    config.wallet_enabled = True
    config.save()
    order = paid["order"]
    wallet_change(
        user=paid["customer"],
        currency=order.currency,
        amount=1000,
        kind="adjustment",
        reference="async-funded-wallet",
        reason="Verified test funding",
    )
    assert (
        request_reduction(
            paid,
            increase=True,
            wallet_extra_consent=True,
            maximum_additional_amount="1000",
        ).status_code
        == 202
    )
    row = OrderReduction.objects.get()
    assert review(paid, row).status_code == 200
    row.refresh_from_db()
    order.refresh_from_db()
    extra = -row.refund_amount
    payment = order.payment
    provider = payment.provider
    provider.is_active = True
    provider.save()
    pending_adapter = SimpleNamespace(
        create_refund=lambda provider, payment, refund: RefundResult(
            "split-pending-provider", refund.amount, refund.currency, "pending"
        )
    )
    monkeypatch.setattr(
        "apps.payments.services.processor._adapter", lambda provider: pending_adapter
    )
    refund, _ = create_refund(
        payment_id=payment.pk,
        amount=order.grand_total,
        reason="Return after edit",
        idempotency_key="split-async",
        actor=paid["customer"],
        manual_reference="TEST-ASYNC-ONLY",
    )
    assert refund.status == "pending" and refund.wallet_amount == extra
    assert (
        paid["customer"].wallet_set.get(currency=order.currency).balance == 1000 - extra
    )

    def verify(provider, raw, signature, **kwargs):
        if signature != "verified-test-signature":
            from apps.payments.providers.base import PaymentProviderError

            raise PaymentProviderError("invalid_signature")

    webhook_adapter = SimpleNamespace(
        verify_webhook=verify, normalize_webhook=lambda payload: payload
    )
    monkeypatch.setattr(
        "apps.payments.services.webhooks.registry.get", lambda code: webhook_adapter
    )
    payload = {
        "event_type": "refund.processed",
        "provider_refund_id": refund.provider_refund_id,
        "amount": str(order.grand_total),
        "currency": order.currency,
        "major_amount": True,
    }
    with pytest.raises(WebhookError):
        process_webhook(
            provider_code=provider.code,
            raw_body=json.dumps(payload).encode(),
            signature="verified-test-signature",
            event_id="wrong-total",
        )
    refund.refresh_from_db()
    assert refund.status == "pending"
    payload["amount"] = str(payment.amount)
    kwargs = dict(
        provider_code=provider.code,
        raw_body=json.dumps(payload).encode(),
        signature="verified-test-signature",
        event_id="verified-bank-portion",
    )
    assert process_webhook(**kwargs)[1] is True
    assert process_webhook(**kwargs)[1] is False
    assert paid["customer"].wallet_set.get(currency=order.currency).balance == 1000
    assert (
        WalletEntry.objects.filter(reference=f"refund-wallet-share-{refund.pk}").count()
        == 1
    )
    payment.refresh_from_db()
    assert payment.refunded_amount == payment.amount
