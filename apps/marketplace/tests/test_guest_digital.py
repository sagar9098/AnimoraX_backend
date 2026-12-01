from datetime import timedelta

import pytest
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.carts.services.cart import create_guest_cart, hash_guest_token
from apps.common.models import MediaAsset
from apps.marketplace.models import (
    DigitalAsset,
    DigitalDownload,
    GuestCheckoutSession,
    GuestDigitalVerification,
)
from apps.marketplace.tests.test_marketplace import place, setup  # noqa: F401
from apps.marketplace.wallets import wallet_change

pytestmark = pytest.mark.django_db


@pytest.fixture
def purchase(request, monkeypatch, settings):
    data = request.getfixturevalue("setup")
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    config = data["config"]
    config.wallet_enabled = True
    config.digital_products_enabled = True
    config.save()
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
        storage_key="test/guest-guide.pdf",
        expires_at=timezone.now() + timedelta(days=1),
    )
    digital = DigitalAsset.objects.create(
        variant=variant, asset=asset, title="Guide", download_limit=1
    )
    wallet_change(
        user=data["customer"],
        currency="INR",
        amount=1000,
        kind="credit",
        reference="guest-digital-funding",
        reason="Test funding",
    )
    order = place(data, "wallet")
    order.guest_email = "guest-buyer@example.com"
    order.save(update_fields=("guest_email",))
    item = order.seller_orders.get(seller=variant.product.seller).items.get(
        variant=variant
    )
    cart, token = create_guest_cart()
    session = GuestCheckoutSession.objects.create(
        user=data["customer"],
        cart=cart,
        email=order.guest_email,
        token_hash=hash_guest_token(token),
        expires_at=timezone.now() + timedelta(days=1),
    )
    client = APIClient()
    client.credentials(HTTP_X_CART_TOKEN=token)
    monkeypatch.setattr(
        "apps.marketplace.guest_digital.secrets.randbelow", lambda n: 123456
    )
    monkeypatch.setattr(
        "apps.marketplace.guest_digital.download_media_asset",
        lambda asset: HttpResponse(b"safe demo file", content_type="application/pdf"),
    )
    return client, item, digital, session


def test_guest_verification_attempts_persist_and_download_is_private(purchase):
    client, item, digital, session = purchase
    base = f"/api/v1/marketplace/guest/digital/{item.pk}/"
    response = client.post(base + "request-code/", {}, format="json")
    assert response.status_code == 202, response.data
    assert "code" not in response.data["data"]
    assert client.post(base + "request-code/", {}, format="json").status_code == 400
    assert (
        client.post(base + "verify/", {"code": "000000"}, format="json").status_code
        == 400
    )
    verification = GuestDigitalVerification.objects.get()
    assert verification.attempts == 1
    assert "123456" not in verification.code_hash
    response = client.post(base + "verify/", {"code": "123456"}, format="json")
    assert response.status_code == 200, response.data
    grant = response.data["data"]["grant"]
    response = client.post(base + "download/", {"grant": grant}, format="json")
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-store"
    assert (
        client.post(base + "download/", {"grant": grant}, format="json").status_code
        == 403
    )
    assert DigitalDownload.objects.filter(digital_asset=digital).count() == 1


def test_guest_code_lockout_cannot_be_reset_immediately(purchase):
    client, item, _, _ = purchase
    base = f"/api/v1/marketplace/guest/digital/{item.pk}/"
    assert client.post(base + "request-code/", {}, format="json").status_code == 202
    for _ in range(5):
        assert (
            client.post(base + "verify/", {"code": "000000"}, format="json").status_code
            == 400
        )
    verification = GuestDigitalVerification.objects.get()
    assert verification.attempts == 5 and verification.blocked_until > timezone.now()
    assert (
        client.post(base + "verify/", {"code": "123456"}, format="json").status_code
        == 400
    )
    assert client.post(base + "request-code/", {}, format="json").status_code == 400
