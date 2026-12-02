import json
from types import SimpleNamespace

import pytest

from apps.marketplace.models import (
    OrderExtraCharge,
    OrderReduction,
    OrderRefundPart,
    Wallet,
    WalletEntry,
)
from apps.marketplace.tests.test_order_reductions import request_reduction, review
from apps.marketplace.tests.test_paid_revisions import paid as paid_fixture
from apps.payments.models import PaymentProvider
from apps.payments.providers.base import (
    PaymentOrderResult,
    PaymentVerificationResult,
    RefundResult,
)
from apps.payments.services.processor import (
    create_refund,
    settled_amount,
)
from apps.payments.services.webhooks import WebhookError, process_webhook

paid = paid_fixture
pytestmark = pytest.mark.django_db


@pytest.fixture
def standalone(paid, monkeypatch):
    calls = {"create": [], "refund": []}
    provider = PaymentProvider.objects.create(
        name="Extra Stripe",
        code="extra-stripe",
        adapter_code="stripe",
        key_secret_env_var="TEST_EXTRA_SECRET",
        webhook_secret_env_var="TEST_EXTRA_WEBHOOK",
        configuration={
            "return_url": "https://shop.example.test/account/orders/{order_id}"
        },
        is_active=True,
    )

    def create(provider, ctx):
        calls["create"].append(ctx.amount)
        assert "/account/wallet" not in provider.configuration["return_url"]
        assert str(paid["order"].pk) in provider.configuration["return_url"]
        return PaymentOrderResult(
            f"extra-{ctx.id}",
            ctx.amount,
            ctx.currency,
            checkout_url=f"https://checkout.example.test/{ctx.id}",
        )

    def verify(provider, ctx, *args):
        return PaymentVerificationResult(
            ctx.provider_order_id,
            f"capture-{ctx.id}",
            ctx.amount,
            ctx.currency,
            "captured",
        )

    def refund(provider, ctx, part):
        calls["refund"].append((provider.code, ctx.amount, part.amount))
        return RefundResult(
            f"refund-{part.id}", part.amount, part.currency, "processed"
        )

    def signature(provider, raw, signature, **kwargs):
        if signature != "verified-test-signature":
            from apps.payments.providers.base import PaymentProviderError

            raise PaymentProviderError("invalid_signature")

    adapter = SimpleNamespace(
        create_order=create,
        verify_payment=verify,
        create_refund=refund,
        verify_webhook=signature,
        normalize_webhook=lambda payload: payload,
    )
    monkeypatch.setattr(
        "apps.marketplace.gateway_order_changes.registry.get", lambda code: adapter
    )
    result = request_reduction(
        paid,
        increase=True,
        extra_payment_method="gateway",
        gateway_extra_consent=True,
        maximum_additional_amount="1000",
    )
    assert result.status_code == 202, result.data
    row = OrderReduction.objects.get()
    assert review(paid, row).status_code == 200
    row.refresh_from_db()
    assert row.status == "awaiting_payment" and row.stock_holds
    return paid, row, provider, calls, adapter


def start(data, row, provider):
    return data["client"].post(
        f"/api/v1/marketplace/order-reductions/{row.pk}/gateway-payment/",
        {"provider": provider.code},
        format="json",
    )


def verify(data, row):
    return data["client"].post(
        f"/api/v1/marketplace/order-reductions/{row.pk}/verify-gateway-payment/",
        {},
        format="json",
    )


def test_direct_charge_changes_original_order_without_wallet(standalone):
    data, row, provider, calls, _ = standalone
    original_amount = data["order"].payment.amount
    assert not Wallet.objects.filter(user=data["customer"]).exists()
    bad = data["client"].post(
        f"/api/v1/marketplace/order-reductions/{row.pk}/gateway-payment/",
        {"provider": provider.code, "amount": "0.01"},
        format="json",
    )
    assert bad.status_code == 400 and not OrderExtraCharge.objects.exists()
    started = start(data, row, provider)
    assert started.status_code == 200
    assert started.data["data"]["gateway_charge"]["checkout_url"].startswith(
        "https://checkout.example.test/"
    )
    assert start(data, row, provider).status_code == 200
    assert calls["create"] == [-row.refund_amount]
    assert verify(data, row).status_code == 200
    assert verify(data, row).status_code == 200
    row.refresh_from_db()
    order = row.order
    assert row.status == "completed" and order.status == "confirmed"
    assert order.grand_total == original_amount - row.refund_amount
    assert (
        order.payment.amount == original_amount
        and settled_amount(order.payment) == order.grand_total
    )
    assert not WalletEntry.objects.filter(order=order).exists()
    assert not Wallet.objects.filter(user=data["customer"]).exists()


def test_refunds_return_each_gateway_its_own_capture(standalone):
    data, row, provider, calls, _ = standalone
    assert start(data, row, provider).status_code == 200
    assert verify(data, row).status_code == 200
    row.refresh_from_db()
    payment = row.order.payment
    amount = row.order.grand_total
    refund, created = create_refund(
        payment_id=payment.pk,
        amount=amount,
        reason="Return edited order",
        idempotency_key="standalone-full-refund",
        actor=data["customer"],
        manual_reference="TEST-PRIMARY-ONLY",
    )
    assert created and refund.status == "processed" and refund.wallet_amount == 0
    assert refund.supplemental_amount == -row.refund_amount
    assert len(calls["refund"]) == 2
    assert sum(call[2] for call in calls["refund"]) == amount
    assert (
        OrderRefundPart.objects.filter(refund=refund, status="processed").count() == 2
    )
    charge = OrderExtraCharge.objects.get(change=row)
    assert charge.refunded_amount == charge.amount
    payment.refresh_from_db()
    assert payment.refunded_amount == payment.amount and settled_amount(payment) == 0
    assert not Wallet.objects.filter(user=data["customer"]).exists()
    assert (
        create_refund(
            payment_id=payment.pk,
            amount=amount,
            reason="Return edited order",
            idempotency_key="standalone-full-refund",
            actor=data["customer"],
            manual_reference="TEST-PRIMARY-ONLY",
        )[1]
        is False
    )
    assert len(calls["refund"]) == 2


def test_signed_capture_and_pending_refund_callbacks_are_idempotent(standalone):
    data, row, provider, calls, adapter = standalone
    assert start(data, row, provider).status_code == 200
    charge = OrderExtraCharge.objects.get(change=row)
    provider.is_active = False
    provider.save()
    payload = {
        "event_type": "payment.captured",
        "provider_order_id": charge.provider_order_id,
        "provider_payment_id": "verified-direct-charge",
        "amount": str(charge.amount),
        "currency": charge.currency,
        "status": "captured",
        "major_amount": True,
    }
    args = dict(
        provider_code=provider.code,
        raw_body=json.dumps(payload).encode(),
        signature="verified-test-signature",
        event_id="extra-capture-event",
    )
    assert process_webhook(**args)[1] is True
    assert process_webhook(**args)[1] is False
    row.refresh_from_db()
    assert row.status == "completed"

    def pending(provider, ctx, part):
        return RefundResult(f"pending-{part.id}", part.amount, part.currency, "pending")

    adapter.create_refund = pending
    root, _ = create_refund(
        payment_id=row.order.payment.pk,
        amount=-row.refund_amount,
        reason="Return extra",
        idempotency_key="standalone-pending",
        actor=data["customer"],
    )
    assert root.status == "pending"
    part = OrderRefundPart.objects.get(refund=root)
    payload = {
        "event_type": "refund.processed",
        "provider_refund_id": part.provider_refund_id,
        "amount": str(part.amount),
        "currency": root.currency,
        "major_amount": True,
    }
    args = dict(
        provider_code=provider.code,
        raw_body=json.dumps(payload).encode(),
        signature="verified-test-signature",
        event_id="extra-refund-event",
    )
    assert process_webhook(**args)[1] is True
    assert process_webhook(**args)[1] is False
    root.refresh_from_db()
    assert root.status == "processed"
    assert not Wallet.objects.filter(user=data["customer"]).exists()


def test_bad_amount_keeps_stock_hold_and_never_confirms(standalone):
    data, row, provider, calls, _ = standalone
    assert start(data, row, provider).status_code == 200
    charge = OrderExtraCharge.objects.get(change=row)
    from rest_framework.exceptions import ValidationError

    from apps.marketplace.gateway_order_changes import capture_charge

    with pytest.raises(ValidationError):
        capture_charge(
            charge_id=charge.pk,
            amount=charge.amount + 1,
            currency=charge.currency,
            provider_order_id=charge.provider_order_id,
            provider_payment_id="wrong-amount",
        )
    row.refresh_from_db()
    assert row.status == "awaiting_payment" and row.stock_holds
    assert start(data, row, provider).status_code == 200 and len(calls["create"]) == 1


def test_reject_before_checkout_releases_only_extra_stock(standalone):
    data, row, provider, calls, _ = standalone
    from apps.inventory.models import InventoryReservation

    assert review(data, row, "reject").status_code == 200
    row.refresh_from_db()
    assert row.status == "rejected" and row.order.status == "confirmed"
    assert not InventoryReservation.objects.filter(
        pk__in=row.stock_holds, status="active"
    ).exists()
    assert start(data, row, provider).status_code == 400 and not calls["create"]


def test_capture_receipt_survives_application_failure(standalone, monkeypatch):
    data, row, provider, calls, _ = standalone
    assert start(data, row, provider).status_code == 200
    import apps.marketplace.order_reductions as reductions

    real_finalize = reductions.finalize_reduction

    def broken(*args):
        raise RuntimeError("Simulated invoice application failure")

    monkeypatch.setattr(reductions, "finalize_reduction", broken)
    assert verify(data, row).status_code == 200
    row.refresh_from_db()
    charge = OrderExtraCharge.objects.get(change=row)
    assert charge.status == "captured" and charge.captured_at
    assert row.status == "manual_review"
    assert verify(data, row).status_code == 200 and len(calls["create"]) == 1
    monkeypatch.setattr(reductions, "finalize_reduction", real_finalize)
    assert review(data, row, "finalize").status_code == 200
    row.refresh_from_db()
    assert row.status == "completed"
    assert not Wallet.objects.filter(user=data["customer"]).exists()


def test_refund_callback_race_can_retry_without_new_refund(standalone):
    data, row, provider, calls, adapter = standalone
    assert start(data, row, provider).status_code == 200
    assert verify(data, row).status_code == 200
    row.refresh_from_db()
    callback = {}

    def early_callback(provider, ctx, part):
        payload = {
            "event_type": "refund.processed",
            "provider_refund_id": f"early-{part.id}",
            "amount": str(part.amount),
            "currency": part.currency,
            "major_amount": True,
        }
        callback.update(
            provider_code=provider.code,
            raw_body=json.dumps(payload).encode(),
            signature="verified-test-signature",
            event_id="early-refund-event",
        )
        with pytest.raises(WebhookError):
            process_webhook(**callback)
        return RefundResult(
            payload["provider_refund_id"], part.amount, part.currency, "pending"
        )

    adapter.create_refund = early_callback
    root, _ = create_refund(
        payment_id=row.order.payment.pk,
        amount=-row.refund_amount,
        reason="Return extra",
        idempotency_key="early-refund",
        actor=data["customer"],
    )
    assert root.status == "pending"
    assert process_webhook(**callback)[1] is True
    assert process_webhook(**callback)[1] is False
    root.refresh_from_db()
    assert root.status == "processed"
    assert not Wallet.objects.filter(user=data["customer"]).exists()


def test_original_refund_replacement_uses_total_of_all_captures(standalone):
    data, row, provider, calls, _ = standalone
    assert start(data, row, provider).status_code == 200
    assert verify(data, row).status_code == 200
    order = OrderReduction.objects.get(pk=row.pk).order
    total = order.grand_total
    items = [
        {"order_item": str(item.pk), "quantity": str(item.quantity)}
        for part in order.seller_orders.all()
        for item in part.items.all()
    ]
    response = data["client"].post(
        "/api/v1/marketplace/paid-revisions/",
        {
            "original_order": str(order.pk),
            "items": items,
            "reason": "Replace the amended order",
            "idempotency_key": "replace-standalone-order",
            "refund_and_repurchase_consent": True,
        },
        format="json",
    )
    assert response.status_code == 202, response.data
    change_id = response.data["data"]["id"]
    response = data["admin"].post(
        f"/api/v1/admin/marketplace/paid-revisions/{change_id}/review/",
        {
            "action": "refund",
            "note": "Refund every captured portion",
            "manual_reference": "TEST-ORIGINAL-ONLY",
        },
        format="json",
    )
    assert response.status_code == 200, response.data
    assert response.data["data"]["status"] == "replacement_ready"
    assert sum(call[2] for call in calls["refund"]) == total
    assert not Wallet.objects.filter(user=data["customer"]).exists()
