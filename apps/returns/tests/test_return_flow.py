import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import CUSTOMER_ROLE
from apps.catalogue.models import ReturnPolicy
from apps.common.media import can_access_media
from apps.common.models import MediaAsset
from apps.orders.models import Order, OrderItem, OrderStatus, SellerOrder
from apps.orders.tests.factories import build_order_setup
from apps.payments.models import Payment, PaymentProvider, Refund
from apps.returns.models import (
    ReturnReplacement,
    ReturnRequest,
    ReversePickupAttempt,
)
from apps.shipping.models import ShippingProvider, ShippingServiceArea

pytestmark = pytest.mark.django_db


@pytest.fixture
def return_setup():
    setup = build_order_setup()
    policy = ReturnPolicy.objects.create(
        name="Thirty day returns",
        code="thirty-day-returns",
        return_window_days=30,
        refund_allowed=True,
        replacement_allowed=True,
    )
    category = setup["variants"][0].product.category
    category.return_policy = policy
    category.save(update_fields=("return_policy", "updated_at"))
    provider = ShippingProvider.objects.get(code="order-manual")
    provider.supports_reverse_pickup = True
    provider.save(update_fields=("supports_reverse_pickup", "updated_at"))
    ShippingServiceArea.objects.filter(provider=provider).update(
        supports_reverse_pickup=True
    )
    quote = setup["client"].post(
        "/api/v1/checkout/quotes/",
        {"address": str(setup["address"].id), "payment_method": "cod"},
        format="json",
    )
    order_response = setup["client"].post(
        "/api/v1/orders/",
        {
            "checkout_quote": quote.json()["data"]["id"],
            "idempotency_key": "phase11-order",
        },
        format="json",
    )
    assert order_response.status_code == 201, order_response.json()
    order = Order.objects.get(pk=order_response.json()["data"]["id"])
    seller_order = SellerOrder.objects.order_by("created_at").first()
    seller_order.status = OrderStatus.DELIVERED
    seller_order.save(update_fields=("status", "updated_at"))
    order.status = OrderStatus.DELIVERED
    order.save(update_fields=("status", "updated_at"))
    payment_provider = PaymentProvider.objects.create(
        name="Returns manual payments",
        code="returns-manual",
        adapter_code=PaymentProvider.Adapter.MANUAL,
        key_secret_env_var="RETURNS_PAYMENT_SECRET",
        webhook_secret_env_var="RETURNS_WEBHOOK_SECRET",
        is_default=True,
    )
    payment = Payment.objects.create(
        order=order,
        provider=payment_provider,
        idempotency_key="phase11-payment",
        status=Payment.Status.CAPTURED,
        amount=order.grand_total,
        currency=order.currency,
        provider_order_id="phase11-provider-order",
        provider_payment_id="phase11-provider-payment",
    )
    seller_client = APIClient()
    seller_client.force_authenticate(seller_order.seller)
    evidence_asset = MediaAsset.objects.create(
        owner=setup["customer"],
        purpose=MediaAsset.Purpose.RETURN_EVIDENCE,
        original_name="damage.png",
        content_type="image/png",
        expected_size=16,
        size=16,
        storage_key=f"tests/{uuid.uuid4().hex}.png",
        status=MediaAsset.Status.CLEAN,
        sha256="a" * 64,
        expires_at=timezone.now() + timedelta(minutes=15),
        uploaded_at=timezone.now(),
        scanned_at=timezone.now(),
    )
    return {
        **setup,
        "order": order,
        "seller_order": seller_order,
        "order_item": OrderItem.objects.filter(seller_order=seller_order).first(),
        "provider": provider,
        "payment": payment,
        "seller_client": seller_client,
        "evidence_asset": evidence_asset,
    }


def submit_return(
    setup,
    resolution="refund",
    quantity="1.000",
    key="return-1",
    evidence=None,
):
    return setup["client"].post(
        "/api/v1/returns/",
        {
            "seller_order": str(setup["seller_order"].id),
            "resolution": resolution,
            "reason": "damaged",
            "customer_note": "Box was damaged.",
            "idempotency_key": key,
            "items": [
                {
                    "order_item": str(setup["order_item"].id),
                    "quantity": quantity,
                }
            ],
            "evidence": (
                [str(setup["evidence_asset"].id)] if evidence is None else evidence
            ),
        },
        format="json",
    )


def test_partial_return_reverse_pickup_and_exact_refund_are_idempotent(return_setup):
    created = submit_return(return_setup)
    repeated = submit_return(return_setup)
    assert created.status_code == 201, created.json()
    assert repeated.status_code == 200
    evidence = created.json()["data"]["evidence"]
    assert evidence[0]["asset"] == str(return_setup["evidence_asset"].id)
    assert evidence[0]["url"].endswith(
        f"/uploads/{return_setup['evidence_asset'].id}/download/"
    )
    outsider = User.objects.create_user(
        email="return-outsider@example.com",
        password="Strong-test-password-123",
    )
    assert can_access_media(
        return_setup["seller_order"].seller,
        return_setup["evidence_asset"],
    )
    assert not can_access_media(outsider, return_setup["evidence_asset"])
    return_id = created.json()["data"]["id"]

    approved = return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/approve/",
        {"note": "Evidence accepted."},
        format="json",
    )
    pickup = return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/create-reverse-pickup/",
        {"idempotency_key": "pickup-1"},
        format="json",
    )
    received = return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/receive/", {}, format="json"
    )
    refunded = return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/process-refund/",
        {"idempotency_key": "return-refund-1"},
        format="json",
    )

    assert approved.status_code == 200, approved.json()
    assert pickup.status_code == 200, pickup.json()
    assert received.status_code == 200, received.json()
    assert refunded.status_code == 200, refunded.json()
    request = ReturnRequest.objects.get(pk=return_id)
    refund = Refund.objects.get(pk=request.refund_id)
    expected_refund = (
        return_setup["order_item"].total / return_setup["order_item"].quantity
    ).quantize(Decimal("0.01"))
    assert request.status == ReturnRequest.Status.COMPLETED
    assert refund.amount == expected_refund
    assert refund.status == Refund.Status.PROCESSED
    assert request.reverse_pickup.tracking_number
    assert request.status_history.count() == 5
    return_setup["payment"].refresh_from_db()
    assert return_setup["payment"].refunded_amount == expected_refund


def test_reverse_pickup_creation_falls_back_to_next_provider(return_setup):
    configuration = {**return_setup["provider"].configuration}
    configuration["fail_shipment_creation"] = True
    return_setup["provider"].configuration = configuration
    return_setup["provider"].save(update_fields=("configuration", "updated_at"))
    fallback = ShippingProvider.objects.create(
        name="Returns fallback",
        code="returns-fallback",
        adapter_code="manual",
        configuration={"base_rate": "8.00"},
        priority=200,
        fallback_enabled=True,
        supports_reverse_pickup=True,
    )
    ShippingServiceArea.objects.create(
        provider=fallback,
        country_code="IN",
        state="rajasthan",
        city="udaipur",
        postal_code="313001",
        supports_reverse_pickup=True,
        maximum_weight="10.000",
    )
    request = submit_return(return_setup).json()["data"]
    return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{request['id']}/approve/", {}, format="json"
    )
    response = return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{request['id']}/create-reverse-pickup/",
        {"idempotency_key": "fallback-pickup"},
        format="json",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["data"]["reverse_pickup"]["provider_code"] == fallback.code
    assert list(ReversePickupAttempt.objects.values_list("outcome", flat=True)) == [
        "error",
        "created",
    ]


def test_over_return_is_rejected_and_customer_lists_are_isolated(return_setup):
    response = submit_return(return_setup, quantity="3.000")
    assert response.status_code == 400
    assert ReturnRequest.objects.count() == 0

    created = submit_return(return_setup)
    assert created.status_code == 201
    outsider = User.objects.create_user(
        email="return-outsider@example.com", password="Strong-test-password-123"
    )
    outsider.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    outsider_client = APIClient()
    outsider_client.force_authenticate(outsider)
    listing = outsider_client.get("/api/v1/returns/")
    assert listing.status_code == 200
    assert listing.json()["data"]["count"] == 0


def test_received_return_can_create_idempotent_replacement(return_setup):
    created = submit_return(
        return_setup, resolution="replacement", key="replacement-return"
    )
    return_id = created.json()["data"]["id"]
    return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/approve/", {}, format="json"
    )
    return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/receive/", {}, format="json"
    )
    first = return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/process-replacement/",
        {"idempotency_key": "replacement-1"},
        format="json",
    )
    second = return_setup["seller_client"].post(
        f"/api/v1/seller/returns/{return_id}/process-replacement/",
        {"idempotency_key": "replacement-1"},
        format="json",
    )
    assert first.status_code == 200, first.json()
    assert second.status_code == 200
    assert ReturnReplacement.objects.count() == 1
    assert (
        ReturnRequest.objects.get(pk=return_id).status == ReturnRequest.Status.COMPLETED
    )


def test_partial_returns_preserve_final_cent_and_allow_remaining_items(return_setup):
    from apps.returns.services import create_return_request

    data = return_setup
    suborder = data["seller_order"]
    item = suborder.items.first()
    item.quantity = Decimal("2.000")
    item.total = Decimal("0.05")
    item.save(update_fields=["quantity", "total"])
    first, _ = create_return_request(
        customer=data["customer"],
        seller_order=suborder.pk,
        resolution="refund",
        reason="First partial",
        customer_note="",
        items=[{"order_item": item.pk, "quantity": "1.000"}],
        evidence=[],
        idempotency_key="rounding-return-1",
    )
    assert first.items.get().refund_amount == Decimal("0.03")
    suborder.status = OrderStatus.PARTIALLY_REFUNDED
    suborder.save(update_fields=["status"])
    second, _ = create_return_request(
        customer=data["customer"],
        seller_order=suborder.pk,
        resolution="refund",
        reason="Final partial",
        customer_note="",
        items=[{"order_item": item.pk, "quantity": "1.000"}],
        evidence=[],
        idempotency_key="rounding-return-2",
    )
    assert second.items.get().refund_amount == Decimal("0.02")
    assert (
        first.items.get().refund_amount + second.items.get().refund_amount == item.total
    )
