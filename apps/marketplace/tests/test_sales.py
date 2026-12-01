from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.carts.models import Cart
from apps.finance.models import SellerLedgerEntry
from apps.inventory.models import Inventory
from apps.marketplace.models import OfflinePaymentMethod, PosSale, Wallet
from apps.marketplace.tests.test_marketplace import place, setup  # noqa: F401


@pytest.fixture
def data(request):
    return request.getfixturevalue("setup")


@pytest.mark.django_db
def test_pos_cash_sale_consumes_stock_issues_invoice_and_preserves_cart(data):
    data["config"].pos_enabled = True
    data["config"].save()
    warehouse = data["inventories"][0].warehouse
    initial_stock = Decimal(data["inventories"][0].on_hand_quantity)
    original_cart = data["cart"]
    client = APIClient()
    client.force_authenticate(data["sellers"][0])
    body = {
        "warehouse": str(warehouse.id),
        "customer": str(data["customer"].id),
        "items": [{"variant": str(data["variants"][0].id), "quantity": "1"}],
        "cash_received": "200",
        "idempotency_key": "pos-test-1",
    }
    result = client.post("/api/v1/seller/marketplace/pos/", body, format="json")
    assert result.status_code == 201, result.json()
    sale = PosSale.objects.select_related("order").get()
    assert sale.order.status == "delivered"
    assert sale.order.payment.status == "captured"
    assert sale.order.payment.provider.adapter_code == "internal_cash"
    assert sale.change_due == Decimal("200") - sale.order.grand_total
    assert sale.order.seller_orders.first().invoice.number
    assert (
        Inventory.objects.get(pk=data["inventories"][0].id).on_hand_quantity
        == initial_stock - 1
    )
    original_cart.refresh_from_db()
    assert original_cart.status == Cart.Status.ACTIVE
    assert original_cart.items.count() == 2
    assert SellerLedgerEntry.objects.filter(seller_order__order=sale.order).count() == 1
    duplicate = client.post("/api/v1/seller/marketplace/pos/", body, format="json")
    assert duplicate.status_code == 201
    assert PosSale.objects.count() == 1


@pytest.mark.django_db
def test_pos_disallows_other_seller_stock_and_unpaid_cash(data):
    data["config"].pos_enabled = True
    data["config"].save()
    client = APIClient()
    client.force_authenticate(data["sellers"][0])
    body = {
        "warehouse": str(data["inventories"][1].warehouse_id),
        "items": [{"variant": str(data["variants"][1].id), "quantity": "1"}],
        "cash_received": "200",
        "idempotency_key": "pos-forbidden",
    }
    assert (
        client.post("/api/v1/seller/marketplace/pos/", body, format="json").status_code
        == 403
    )
    body.update(
        {
            "warehouse": str(data["inventories"][0].warehouse_id),
            "items": [{"variant": str(data["variants"][0].id), "quantity": "1"}],
            "cash_received": "1",
        }
    )
    result = client.post("/api/v1/seller/marketplace/pos/", body, format="json")
    assert result.status_code == 400, result.json()
    assert not PosSale.objects.exists()


@pytest.mark.django_db
def test_offline_payment_requires_admin_review_and_manual_refund_reference(data):
    data["config"].offline_payment_enabled = True
    data["config"].save()
    method = OfflinePaymentMethod.objects.create(
        name="Bank", instructions="Transfer to the configured bank"
    )
    order = place(data, "offline")
    assert order.status == "payment_pending"
    submitted = data["client"].post(
        "/api/v1/marketplace/offline-payments/",
        {
            "order": str(order.id),
            "method": str(method.id),
            "transaction_reference": "BANK-123",
        },
        format="json",
    )
    assert submitted.status_code == 201, submitted.json()
    submission_id = submitted.json()["data"]["id"]
    url = f"/api/v1/admin/marketplace/offline-payments/{submission_id}/review/"
    body = {"status": "approved", "note": "Transfer verified in bank statement"}
    assert data["client"].post(url, body, format="json").status_code == 403
    reviewed = data["admin_client"].post(url, body, format="json")
    assert reviewed.status_code == 200, reviewed.json()
    order.refresh_from_db()
    assert order.status == "confirmed"
    payment = order.payment
    refund_body = {
        "payment": str(payment.id),
        "amount": str(payment.amount),
        "reason": "Manual refund",
        "idempotency_key": "cash-refund",
    }
    denied = data["admin_client"].post(
        "/api/v1/admin/payments/refunds/", refund_body, format="json"
    )
    assert denied.status_code == 400
    refund_body["manual_reference"] = "BANK-REFUND-123"
    refunded = data["admin_client"].post(
        "/api/v1/admin/payments/refunds/", refund_body, format="json"
    )
    assert refunded.status_code == 201, refunded.json()
    assert refunded.json()["data"]["status"] == "processed"
    assert not Wallet.objects.filter(user=data["customer"], balance__gt=0).exists()
