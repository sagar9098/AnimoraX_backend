from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.common.models import MediaAsset
from apps.marketplace.funding import capture_topup
from apps.marketplace.models import (
    Broadcast,
    BroadcastDelivery,
    DigitalAsset,
    DigitalDownload,
    Wallet,
    WalletTopUp,
)
from apps.marketplace.notifications import process_broadcasts
from apps.marketplace.social import finish_google_login
from apps.marketplace.tests.test_marketplace import place, setup  # noqa: F401
from apps.marketplace.wallets import wallet_change
from apps.payments.models import PaymentProvider


@pytest.fixture
def data(request):
    return request.getfixturevalue("setup")


@pytest.mark.django_db
def test_topup_capture_is_exact_and_idempotent(data):
    provider = PaymentProvider.objects.create(
        name="Test hosted",
        code="test-hosted",
        adapter_code="stripe",
        key_secret_env_var="TEST_SECRET",
        webhook_secret_env_var="TEST_WEBHOOK",
    )
    topup = WalletTopUp.objects.create(
        user=data["customer"],
        provider=provider,
        amount=100,
        bonus=10,
        currency="INR",
        status="created",
        provider_order_id="hosted-1",
        idempotency_key="fund-1",
    )
    with pytest.raises(ValidationError):
        capture_topup(
            topup_id=topup.id,
            amount=Decimal("99"),
            currency="INR",
            provider_payment_id="paid-1",
        )
    for _ in range(2):
        capture_topup(
            topup_id=topup.id,
            amount=Decimal("100"),
            currency="INR",
            provider_payment_id="paid-1",
        )
    assert Wallet.objects.get(user=data["customer"]).balance == 110


@pytest.mark.django_db
def test_downloads_require_capture_ownership_and_enforce_limit(data, monkeypatch):
    from django.http import HttpResponse

    data["config"].wallet_enabled = True
    data["config"].digital_products_enabled = True
    data["config"].save()
    variant = data["variants"][0]
    variant.requires_shipping = False
    variant.save()
    asset = MediaAsset.objects.create(
        owner=data["sellers"][0],
        purpose="digital_product",
        original_name="guide.pdf",
        content_type="application/pdf",
        expected_size=8,
        size=8,
        status="clean",
        storage_key="test/guide.pdf",
        expires_at=timezone.now() + timedelta(days=1),
    )
    digital = DigitalAsset.objects.create(
        variant=variant, asset=asset, title="Guide", download_limit=1
    )
    wallet_change(
        user=data["customer"],
        currency="INR",
        amount=1000,
        kind="adjustment",
        reference="download-credit",
        reason="Test credit",
    )
    order = place(data, "wallet")
    item = order.seller_orders.get(seller=variant.product.seller).items.get(
        variant=variant
    )
    monkeypatch.setattr(
        "apps.marketplace.digital.download_media_asset",
        lambda asset: HttpResponse(b"%PDF-test", content_type="application/pdf"),
    )
    url = f"/api/v1/marketplace/downloads/{item.id}/download/"
    other = APIClient()
    other.force_authenticate(data["sellers"][1])
    assert other.get(url).status_code == 403
    response = data["client"].get(url)
    assert (
        response.status_code == 200 and response["Cache-Control"] == "private, no-store"
    )
    assert DigitalDownload.objects.filter(digital_asset=digital).count() == 1
    assert data["client"].get(url).status_code == 403
    order.payment.status = "refunded"
    order.payment.save()
    assert data["client"].get("/api/v1/marketplace/downloads/").json()["data"] == []


@pytest.mark.django_db
def test_broadcast_queue_does_not_duplicate_recipients(data):
    broadcast = Broadcast.objects.create(
        subject="Update",
        body="A new collection",
        audience="customers",
        channel="in_app",
        scheduled_at=timezone.now(),
    )
    assert process_broadcasts() == 1
    assert process_broadcasts() == 0
    assert BroadcastDelivery.objects.filter(broadcast=broadcast).count() == 1
    broadcast.refresh_from_db()
    assert broadcast.completed_at is not None


@pytest.mark.django_db
def test_google_login_rejects_browser_state_before_token_exchange(data, monkeypatch):
    from apps.marketplace.models import IntegrationSettings

    IntegrationSettings.objects.create(
        pk=1,
        google_login_enabled=True,
        google_redirect_uri="http://127.0.0.1:3000/api/auth/google/callback",
    )
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    with pytest.raises(ValidationError, match="state is invalid"):
        finish_google_login(code="code", state="state-one", browser_state="state-two")


@pytest.mark.django_db
def test_reports_are_seller_scoped_and_export_csv(data):
    place(data, "cod")
    client = APIClient()
    client.force_authenticate(data["sellers"][0])
    url = "/api/v1/seller/marketplace/reports/"
    result = client.get(url, {"kind": "sales"})
    assert result.status_code == 200, result.json()
    assert sum(row["orders"] for row in result.json()["data"]["rows"]) == 1
    exported = client.get(url, {"kind": "stock", "output": "csv"})
    assert exported.status_code == 200 and exported["Content-Type"].startswith(
        "text/csv"
    )
    assert data["variants"][0].sku.encode() in exported.content
    assert data["variants"][1].sku.encode() not in exported.content
