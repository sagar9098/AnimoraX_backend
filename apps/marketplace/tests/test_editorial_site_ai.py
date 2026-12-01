from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient, APIRequestFactory

from apps.accounts.models import User
from apps.marketplace.ai_history import account_ai_usage, save_shopping_conversation
from apps.marketplace.models import (
    AIUsage,
    ContentPage,
    ContentTranslation,
    ErrorRoute,
    IntegrationSettings,
)
from apps.marketplace.site_operations import ErrorRouteSerializer
from apps.orders.tests.factories import build_order_setup
from apps.shipping.tests.test_shipment_flow import pack_and_ship
from apps.shipping.tests.test_shipment_flow import shipment_setup as _shipment_setup

shipment_setup = _shipment_setup

pytestmark = pytest.mark.django_db


def test_editorial_draft_private_until_publish_and_translations():
    admin = User.objects.create_superuser(
        email="editor@example.com", password="test-password"
    )
    page = ContentPage.objects.create(
        kind="blog",
        title="Published title",
        slug="editorial-test",
        body="Published content",
        published=True,
    )
    client = APIClient()
    client.force_authenticate(admin)
    base = f"/api/v1/admin/marketplace/editorial/{page.pk}/"
    response = client.post(
        base + "save-draft/",
        {
            "title": "Draft title",
            "body": "Private draft content",
            "base_updated_at": page.updated_at.isoformat(),
        },
        format="json",
    )
    assert response.status_code == 200, response.data
    public = APIClient().get("/api/v1/marketplace/content/editorial-test/")
    assert public.data["data"]["title"] == "Published title"
    assert "draft_data" not in public.data["data"]
    page.refresh_from_db()
    assert (
        client.post(
            base + "publish-draft/",
            {"base_updated_at": page.updated_at.isoformat()},
            format="json",
        ).status_code
        == 200
    )
    page.refresh_from_db()
    assert page.title == "Draft title"
    assert page.revisions.get().snapshot["body"] == "Published content"
    ContentTranslation.objects.create(
        page=page, locale="hi", title="Translated title", body="Translated article"
    )
    response = APIClient().get(
        "/api/v1/marketplace/content/editorial-test/", HTTP_ACCEPT_LANGUAGE="hi"
    )
    assert response.data["data"]["title"] == "Translated title"


def test_product_translation_store_isolation():
    data = build_order_setup()
    product = data["variants"][0].product
    client = APIClient()
    client.force_authenticate(data["sellers"][1])
    result = client.post(
        "/api/v1/seller/marketplace/product-translations/",
        {"product": str(product.pk), "locale": "hi", "name": "Translated name"},
        format="json",
    )
    assert result.status_code == 403, result.data
    client.force_authenticate(product.seller)
    result = client.post(
        "/api/v1/seller/marketplace/product-translations/",
        {"product": str(product.pk), "locale": "hi", "name": "Translated name"},
        format="json",
    )
    assert result.status_code == 201, result.data
    public = APIClient().get(
        f"/api/v1/products/{product.pk}/", HTTP_ACCEPT_LANGUAGE="hi"
    )
    assert public.status_code == 200
    assert public.data["data"]["name"] == "Translated name"


def test_public_redirect_rejects_external_private_and_loops():
    for destination in (
        "https://evil.example",
        "//evil.example",
        "/account/orders",
        "/old",
    ):
        serializer = ErrorRouteSerializer(
            data={"path": "/old", "redirect_to": destination, "is_active": True}
        )
        assert not serializer.is_valid()
    ErrorRoute.objects.create(path="/next", redirect_to="/old", is_active=True)
    serializer = ErrorRouteSerializer(
        data={"path": "/old", "redirect_to": "/next", "is_active": True}
    )
    assert not serializer.is_valid()
    response = APIClient().get("/api/v1/marketplace/resolve-path/", {"path": "/next"})
    assert response.status_code == 200
    assert response.data["data"]["location"] == "/old"


def test_daily_ai_limits_failed_attempts_and_owner_history():
    user = User.objects.create_user(email="ai@example.com")
    request = APIRequestFactory().post("/")
    request.user = user
    config, _ = IntegrationSettings.objects.get_or_create(pk=1)
    config.ai_seller_daily_limit = 1
    config.save()
    with pytest.raises(RuntimeError), account_ai_usage(request, "product_copy"):
        raise RuntimeError("provider failed")
    with account_ai_usage(request, "product_copy"):
        pass
    with pytest.raises(ValidationError), account_ai_usage(request, "product_copy"):
        pass
    assert AIUsage.objects.filter(status="completed").count() == 1
    conversation = save_shopping_conversation(
        request, "Find a desk lamp", "Here are matching items", []
    )
    other = User.objects.create_user(email="other-ai@example.com")
    client = APIClient()
    client.force_authenticate(other)
    assert (
        client.get(
            f"/api/v1/marketplace/ai/conversations/{conversation.pk}/"
        ).status_code
        == 404
    )


def test_delivery_estimate_history_is_owned_and_repeatable(shipment_setup):
    data = shipment_setup
    shipment = pack_and_ship(data)
    # Existing shipping factory returns either a shipment or its response envelope.
    from apps.shipping.models import Shipment

    if not isinstance(shipment, Shipment):
        shipment = Shipment.objects.get(seller_order=data["seller_orders"][0])
    client = APIClient()
    client.force_authenticate(shipment.seller_order.seller)
    payload = {
        "estimated_delivery_at": (timezone.now() + timedelta(days=3)).isoformat(),
        "reason": "Weather delay",
        "idempotency_key": "estimate-test",
    }
    url = f"/api/v1/seller/marketplace/shipments/{shipment.pk}/estimate/"
    assert client.post(url, payload, format="json").status_code == 201
    assert client.post(url, payload, format="json").status_code == 200
    assert shipment.estimate_changes.count() == 1
