import base64
import hashlib
import json
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from rest_framework.test import APIClient

from apps.engagement.delivery import NotificationDeliveryError
from apps.engagement.models import Notification, NotificationTemplate
from apps.marketplace.models import (
    CommerceExpense,
    IntegrationSettings,
    PushDevice,
    PushReceipt,
)
from apps.marketplace.push import access_token, deliver_push
from apps.orders.tests.factories import build_order_setup
from apps.shipping.tests.test_shipment_flow import shipment_setup  # noqa: F401
from apps.storefront.models import Wishlist, WishlistItem

pytestmark = pytest.mark.django_db


def test_firebase_oauth_uses_signed_service_account_jwt_and_cache(monkeypatch):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    monkeypatch.setenv(
        "TEST_FIREBASE_ACCOUNT",
        json.dumps(
            {
                "project_id": "oauth-test",
                "client_email": "push@oauth-test.iam.gserviceaccount.com",
                "private_key": pem,
            }
        ),
    )
    config = SimpleNamespace(
        firebase_service_account_env_var="TEST_FIREBASE_ACCOUNT",
        firebase_project_id="oauth-test",
    )
    calls = []

    def exchange(url, payload, form=False):
        calls.append(url)
        assert form
        header, body, signature = payload["assertion"].encode().split(b".")
        private.public_key().verify(
            base64.urlsafe_b64decode(signature + b"=="),
            header + b"." + body,
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        claims = json.loads(base64.urlsafe_b64decode(body + b"=="))
        assert claims["aud"] == "https://oauth2.googleapis.com/token"
        assert claims["exp"] - claims["iat"] == 3600
        assert "firebase.messaging" in claims["scope"]
        return {"access_token": "short-lived-oauth", "expires_in": 3600}

    monkeypatch.setattr("apps.marketplace.push.request_json", exchange)
    assert access_token(config) == "short-lived-oauth"
    assert access_token(config) == "short-lived-oauth"
    assert len(calls) == 1


def client(user):
    result = APIClient()
    result.force_authenticate(user)
    return result


@pytest.fixture
def orders(request):
    return request.getfixturevalue("shipment_setup")


def test_customer_and_tax_reports_keep_seller_totals_separate(orders):
    from apps.billing.models import Invoice
    from apps.billing.services import issue_invoice

    for order in orders["seller_orders"]:
        issue_invoice(order)
    seller_order = orders["seller_orders"][0]
    seller = orders["seller_clients"][seller_order.seller_id]
    url = "/api/v1/seller/marketplace/reports/"
    customers = seller.get(url, {"kind": "customers"}).data["data"]["rows"]
    assert len(customers) == 1
    assert customers[0]["ordered_total"] == seller_order.grand_total
    taxes = seller.get(url, {"kind": "tax"}).data["data"]["rows"]
    invoice = Invoice.objects.get(seller_order=seller_order)
    assert sum(row["tax"] for row in taxes) == invoice.tax_total
    assert (
        sum(row["cgst"] + row["sgst"] + row["igst"] for row in taxes)
        == invoice.tax_total
    )
    exported = seller.get(url, {"kind": "tax", "output": "csv"})
    assert exported.status_code == 200
    assert b"cgst" in exported.content
    assert (
        seller.get(
            url, {"kind": "tax", "start": "2000-01-02", "end": "2000-01-01"}
        ).status_code
        == 400
    )


def test_device_ownership_and_public_configuration():
    data = build_order_setup()
    user = data["client"].handler._force_user
    IntegrationSettings.objects.create(
        pk=1,
        push_enabled=True,
        firebase_project_id="test-project",
        firebase_vapid_key="public-key",
    )
    url = "/api/v1/marketplace/push/device/"
    token = "private-device-registration-token"
    response = data["client"].post(url, {"token": token}, format="json")
    assert response.status_code == 200, response.data
    assert token not in str(response.data)
    other = client(data["sellers"][0])
    assert other.post(url, {"token": token}, format="json").status_code == 400
    other.delete(url, {"token": token}, format="json")
    assert PushDevice.objects.get(user=user).is_active
    data["client"].delete(url, {"token": token}, format="json")
    assert not PushDevice.objects.get(user=user).is_active
    public = APIClient().get("/api/v1/marketplace/push/config/")
    assert public.status_code == 200
    assert "service_account" not in str(public.data)
    assert "private_key" not in str(public.data)


def test_push_retry_does_not_resend_successful_devices(monkeypatch):
    data = build_order_setup()
    user = data["client"].handler._force_user
    IntegrationSettings.objects.create(
        pk=1, push_enabled=True, firebase_project_id="test-project"
    )
    template = NotificationTemplate.objects.create(
        code="test-push",
        channel="push",
        subject_template="Update",
        body_template="Order update",
    )
    notification = Notification.objects.create(
        template=template,
        user=user,
        channel="push",
        subject="Order update",
        body="Your order is ready",
    )
    for token in ("one", "two"):
        PushDevice.objects.create(
            user=user,
            token=token,
            token_digest=hashlib.sha256(token.encode()).hexdigest(),
        )
    monkeypatch.setattr("apps.marketplace.push.access_token", lambda config: "oauth")
    calls = []
    fail_second = True

    def send(url, payload, headers):
        calls.append(payload["message"]["token"])
        if payload["message"]["token"] == "two" and fail_second:
            raise NotificationDeliveryError("provider_unavailable")
        return {"name": "projects/test/messages/123"}

    monkeypatch.setattr("apps.marketplace.push.request_json", send)
    with pytest.raises(NotificationDeliveryError):
        deliver_push(notification)
    fail_second = False
    deliver_push(notification)
    assert calls.count("one") == 1
    assert calls.count("two") == 2
    assert PushReceipt.objects.filter(status="sent").count() == 2


def test_unregistered_push_token_is_disabled(monkeypatch):
    data = build_order_setup()
    user = data["client"].handler._force_user
    IntegrationSettings.objects.create(
        pk=1, push_enabled=True, firebase_project_id="test-project"
    )
    device = PushDevice.objects.create(
        user=user, token="expired", token_digest="x" * 64
    )
    template = NotificationTemplate.objects.create(
        code="test-push",
        channel="push",
        subject_template="Update",
        body_template="Order update",
    )
    notification = Notification.objects.create(
        template=template,
        user=user,
        channel="push",
        subject="Update",
        body="Order update",
    )
    monkeypatch.setattr("apps.marketplace.push.access_token", lambda config: "oauth")

    def send(*args, **kwargs):
        raise HTTPError(
            "https://fcm.googleapis.com",
            404,
            "Not found",
            {},
            BytesIO(b'{"error":{"details":[{"errorCode":"UNREGISTERED"}]}}'),
        )

    monkeypatch.setattr("apps.marketplace.push.request_json", send)
    with pytest.raises(NotificationDeliveryError):
        deliver_push(notification)
    device.refresh_from_db()
    assert not device.is_active


def test_expense_and_wishlist_reports_are_store_scoped():
    data = build_order_setup()
    seller = client(data["sellers"][0])
    other = client(data["sellers"][1])
    url = "/api/v1/seller/marketplace/expenses/"
    expense = seller.post(
        url,
        {
            "category": "Packing",
            "amount": "25.00",
            "description": "Packaging supplies",
            "incurred_on": "2026-11-30",
            "reference": "receipt-1",
        },
        format="json",
    )
    assert expense.status_code == 201, expense.data
    assert other.get(url).data["data"]["count"] == 0
    assert (
        seller.post(
            url,
            {
                "category": "Packing",
                "amount": "25.00",
                "description": "Duplicate",
                "incurred_on": "2026-11-30",
                "reference": "receipt-1",
            },
            format="json",
        ).status_code
        == 400
    )
    assert CommerceExpense.objects.count() == 1
    wishlist = Wishlist.objects.create(user=data["client"].handler._force_user)
    WishlistItem.objects.create(wishlist=wishlist, product=data["variants"][0].product)
    WishlistItem.objects.create(wishlist=wishlist, product=data["variants"][1].product)
    report = seller.get("/api/v1/seller/marketplace/reports/", {"kind": "wishlist"})
    assert len(report.data["data"]["rows"]) == 1
    assert (
        report.data["data"]["rows"][0]["product_id"] == data["variants"][0].product_id
    )
    expenses = seller.get(
        "/api/v1/seller/marketplace/reports/",
        {"kind": "expenses", "start": "2026-12-01"},
    )
    assert expenses.data["data"]["rows"] == []
