from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import ADMIN_ROLE
from apps.finance.models import (
    CommissionRule,
    SellerLedgerEntry,
    Settlement,
    SettlementLine,
)
from apps.finance.services import record_return_refund, seller_report
from apps.orders.models import Order, OrderStatus, SellerOrder
from apps.orders.tests.factories import build_order_setup
from apps.payments.models import Payment, PaymentProvider, Refund
from apps.returns.models import ReturnItem, ReturnRequest

pytestmark = pytest.mark.django_db


@pytest.fixture
def finance_setup():
    setup = build_order_setup()
    quote = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "cod"},
        format="json",
    )
    order_response = setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote.json()["data"]["id"],
            "idempotency_key": "phase13-order",
        },
        format="json",
    )
    order = Order.objects.get(pk=order_response.json()["data"]["id"])
    seller_orders = list(
        SellerOrder.objects.select_related("seller", "order").order_by("created_at")
    )
    for suborder in seller_orders:
        suborder.status = OrderStatus.DELIVERED
        suborder.save(update_fields=("status", "updated_at"))
    order.status = OrderStatus.DELIVERED
    order.save(update_fields=("status", "updated_at"))
    admin = User.objects.create_user(
        email="phase13-admin@example.com", password="Strong-test-password-123"
    )
    admin.groups.add(Group.objects.get(name=ADMIN_ROLE))
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    seller_clients = {}
    for suborder in seller_orders:
        client = APIClient()
        client.force_authenticate(suborder.seller)
        seller_clients[suborder.seller_id] = client
    now = timezone.now()
    CommissionRule.objects.create(
        name="Global ten percent",
        scope=CommissionRule.Scope.GLOBAL,
        rate="10.00",
        priority=100,
        effective_from=now - timedelta(days=1),
    )
    CommissionRule.objects.create(
        name="Preferred seller eight percent",
        scope=CommissionRule.Scope.SELLER,
        seller=seller_orders[0].seller,
        rate="8.00",
        priority=500,
        effective_from=now - timedelta(days=1),
    )
    return {
        **setup,
        "order": order,
        "seller_orders": seller_orders,
        "admin": admin,
        "admin_client": admin_client,
        "seller_clients": seller_clients,
        "now": now,
    }


def test_reconcile_is_idempotent_and_seller_rule_precedes_global(finance_setup):
    first = finance_setup["admin_client"].post(
        "/api/v1/admin/finance/ledger/reconcile/", {}, format="json"
    )
    second = finance_setup["admin_client"].post(
        "/api/v1/admin/finance/ledger/reconcile/", {}, format="json"
    )
    assert first.status_code == 200, first.json()
    assert first.json()["data"]["created_entries"] == 2
    assert second.json()["data"]["created_entries"] == 0
    assert SellerLedgerEntry.objects.count() == 2
    preferred = SellerLedgerEntry.objects.get(
        seller=finance_setup["seller_orders"][0].seller
    )
    base = sum(
        (
            item.subtotal - item.promotion_discount - item.coupon_discount
            for item in finance_setup["seller_orders"][0].items.all()
        ),
        Decimal("0.00"),
    )
    expected_commission = (base * Decimal("0.08")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    assert preferred.commission_amount == expected_commission
    assert preferred.net_amount == preferred.gross_amount - expected_commission
    with pytest.raises(TypeError, match="immutable"):
        preferred.save()


def test_completed_item_refund_reverses_matching_earnings_once(finance_setup):
    finance_setup["admin_client"].post(
        "/api/v1/admin/finance/ledger/reconcile/", {}, format="json"
    )
    suborder = finance_setup["seller_orders"][0]
    item = suborder.items.first()
    provider = PaymentProvider.objects.create(
        name="Finance manual",
        code="finance-manual",
        adapter_code=PaymentProvider.Adapter.MANUAL,
        key_secret_env_var="FINANCE_PAYMENT_SECRET",
        webhook_secret_env_var="FINANCE_WEBHOOK_SECRET",
        is_default=True,
    )
    payment = Payment.objects.create(
        order=finance_setup["order"],
        provider=provider,
        idempotency_key="finance-payment",
        status=Payment.Status.PARTIALLY_REFUNDED,
        amount=finance_setup["order"].grand_total,
        refunded_amount="1.00",
        currency=finance_setup["order"].currency,
    )
    refund_amount = (item.total / item.quantity).quantize(Decimal("0.01"))
    refund = Refund.objects.create(
        payment=payment,
        idempotency_key="finance-refund",
        amount=refund_amount,
        currency=payment.currency,
        status=Refund.Status.PROCESSED,
        provider_refund_id="finance-refund-provider",
        processed_at=timezone.now(),
    )
    request = ReturnRequest.objects.create(
        order=finance_setup["order"],
        seller_order=suborder,
        customer=finance_setup["customer"],
        idempotency_key="finance-return",
        status=ReturnRequest.Status.COMPLETED,
        resolution=ReturnRequest.Resolution.REFUND,
        reason="damaged",
        refund=refund,
        completed_at=timezone.now(),
    )
    ReturnItem.objects.create(
        return_request=request,
        order_item=item,
        quantity="1.000",
        refund_amount=refund_amount,
        policy_snapshot={},
    )
    entry, created = record_return_refund(return_request=request)
    repeated, repeated_created = record_return_refund(return_request=request)
    # The preferred seller pays 8% on merchandise, excluding tax and freight.
    expected_commission_reversal = (
        (item.subtotal - item.promotion_discount - item.coupon_discount)
        / item.quantity
        * Decimal("0.08")
    ).quantize(Decimal("0.01"))
    assert created is True
    assert repeated_created is False
    assert repeated.id == entry.id
    assert entry.gross_amount == -refund_amount
    assert entry.commission_amount == -expected_commission_reversal
    assert entry.net_amount == -(refund_amount - expected_commission_reversal)


def test_adjustments_penalties_and_settlement_are_auditable(finance_setup):
    finance_setup["admin_client"].post(
        "/api/v1/admin/finance/ledger/reconcile/", {}, format="json"
    )
    seller = finance_setup["seller_orders"][0].seller
    adjustment = finance_setup["admin_client"].post(
        "/api/v1/admin/finance/ledger/adjustments/",
        {
            "seller": str(seller.id),
            "amount": "20.00",
            "entry_type": "adjustment",
            "description": "Service credit",
            "idempotency_key": "finance-adjustment",
        },
        format="json",
    )
    penalty = finance_setup["admin_client"].post(
        "/api/v1/admin/finance/ledger/adjustments/",
        {
            "seller": str(seller.id),
            "amount": "5.00",
            "entry_type": "penalty",
            "description": "SLA penalty",
            "idempotency_key": "finance-penalty",
        },
        format="json",
    )
    assert adjustment.status_code == 201, adjustment.json()
    assert penalty.status_code == 201, penalty.json()
    assert Decimal(penalty.json()["data"]["net_amount"]) == Decimal("-5.00")
    settlement = finance_setup["admin_client"].post(
        "/api/v1/admin/finance/settlements/",
        {
            "seller": str(seller.id),
            "period_start": (finance_setup["now"] - timedelta(days=2)).isoformat(),
            "period_end": (timezone.now() + timedelta(days=1)).isoformat(),
            "idempotency_key": "settlement-1",
        },
        format="json",
    )
    assert settlement.status_code == 201, settlement.json()
    settlement_id = settlement.json()["data"]["id"]
    assert SettlementLine.objects.filter(settlement_id=settlement_id).count() == 3
    duplicate_allocation = finance_setup["admin_client"].post(
        "/api/v1/admin/finance/settlements/",
        {
            "seller": str(seller.id),
            "period_start": (finance_setup["now"] - timedelta(days=2)).isoformat(),
            "period_end": (timezone.now() + timedelta(days=1)).isoformat(),
            "idempotency_key": "settlement-2",
        },
        format="json",
    )
    assert duplicate_allocation.status_code == 400
    assert Settlement.objects.count() == 1
    approved = finance_setup["admin_client"].post(
        f"/api/v1/admin/finance/settlements/{settlement_id}/transition/",
        {"status": "approved", "note": "Reviewed."},
        format="json",
    )
    missing_reference = finance_setup["admin_client"].post(
        f"/api/v1/admin/finance/settlements/{settlement_id}/transition/",
        {"status": "paid"},
        format="json",
    )
    paid = finance_setup["admin_client"].post(
        f"/api/v1/admin/finance/settlements/{settlement_id}/transition/",
        {"status": "paid", "payout_reference": "BANK-UTR-1"},
        format="json",
    )
    assert approved.status_code == 200
    assert missing_reference.status_code == 400
    assert paid.status_code == 200
    record = Settlement.objects.get(pk=settlement_id)
    assert record.status == Settlement.Status.PAID
    assert record.status_history.count() == 3


def test_seller_report_is_isolated_and_reconciles_ledger(finance_setup):
    finance_setup["admin_client"].post(
        "/api/v1/admin/finance/ledger/reconcile/", {}, format="json"
    )
    first = finance_setup["seller_orders"][0]
    client = finance_setup["seller_clients"][first.seller_id]
    response = client.get("/api/v1/seller/finance/report/")
    assert response.status_code == 200, response.json()
    totals, entries = seller_report(seller=first.seller)
    assert Decimal(response.json()["data"]["summary"]["net"]) == totals["net"]
    assert len(response.json()["data"]["entries"]) == entries.count() == 1
    ledger = client.get("/api/v1/seller/finance/ledger/")
    assert ledger.json()["data"]["count"] == 1
    assert ledger.json()["data"]["results"][0]["seller"] == str(first.seller_id)

    downloaded = finance_setup["admin_client"].get(
        f"/api/v1/admin/finance/reports/{first.seller_id}/",
        {"output": "csv"},
    )
    assert downloaded.status_code == 200
    assert downloaded["Content-Type"].startswith("text/csv")
    assert "attachment;" in downloaded["Content-Disposition"]
    assert b"summary,currency,gross,tax,commission,net" in downloaded.content
    assert first.seller_order_number.encode() in downloaded.content
