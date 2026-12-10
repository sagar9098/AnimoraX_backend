from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.carts.models import Cart, CartItem
from apps.carts.services.pricing import calculate_cart_total
from apps.carts.tests import test_cart_api as cart_fixtures
from apps.storefront.models import GiftCampaign, StorefrontBranding

pytestmark = pytest.mark.django_db
cart_setup = cart_fixtures.cart_setup
ADMIN = "/api/v1/admin/storefront/gift-campaigns/"
PUBLIC = "/api/v1/storefront/campaigns/"


def test_campaign_publication_discount_and_unpublish_lifecycle(cart_setup):
    admin = User.objects.create_superuser(
        email="gift-admin@example.test", password="Gifts-123!"
    )
    client = APIClient()
    client.force_authenticate(admin)
    variant = cart_setup["variant"]
    data = {
        "title": "Winter favourites",
        "slug": "winter-gifts",
        "products": [str(variant.product_id)],
        "seo_title": "Our Winter Gifts",
        "seo_keywords": "winter, gifts",
        "discount_enabled": True,
        "discount_type": "percentage",
        "discount_value": "15",
        "is_published": False,
    }
    assert APIClient().post(ADMIN, data, format="json").status_code in (401, 403)
    result = client.post(ADMIN, data, format="json")
    assert result.status_code == 201, result.data
    assert (
        client.get(ADMIN, {"page_size": 100}).data["data"]["results"][0]["page_path"]
        == "/campaigns/winter-gifts"
    )
    campaign = GiftCampaign.objects.get(slug="winter-gifts")
    assert APIClient().get(PUBLIC + "winter-gifts/").status_code == 404
    cart = Cart.objects.create(user=cart_setup["customer"])
    CartItem.objects.create(cart=cart, variant=variant, quantity=Decimal("2"))
    assert calculate_cart_total(cart)["item_discount"] == Decimal("0")
    path = f"{ADMIN}{campaign.pk}/"
    assert client.patch(path, {"is_published": True}, format="json").status_code == 200
    page = APIClient().get(PUBLIC + "winter-gifts/")
    assert page.status_code == 200, page.data
    assert (
        APIClient().get(PUBLIC, {"page_size": 100}).data["data"]["results"][0]["slug"]
        == "winter-gifts"
    )
    assert page.data["data"]["seo_keywords"] == "winter, gifts"
    assert len(page.data["data"]["products"]) == 1
    assert Decimal(page.data["data"]["offer"]["value"]) == 15
    assert calculate_cart_total(cart)["item_discount"] == Decimal("30")
    StorefrontBranding.objects.create(
        pk=1,
        effect_settings={
            "christmas": {
                "hero_href": "/campaigns/winter-gifts",
                "ribbon_href": "/shop",
            }
        },
    )
    assert (
        client.patch(path, {"slug": "winter-renamed"}, format="json").status_code == 200
    )
    links = StorefrontBranding.objects.get(pk=1).effect_settings["christmas"]
    assert links["hero_href"] == "/campaigns/winter-renamed"
    assert links["ribbon_href"] == "/shop"
    assert APIClient().get(PUBLIC + "winter-renamed/").status_code == 200
    campaign.refresh_from_db()
    promo_id = campaign.promotion_id
    assert (
        client.patch(
            f"/api/v1/admin/marketplace/promotions/{promo_id}/",
            {"value": "50"},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.patch(
            path, {"discount_type": "fixed", "discount_value": "7"}, format="json"
        ).status_code
        == 200
    )
    assert calculate_cart_total(cart)["item_discount"] == Decimal("14")
    assert client.patch(path, {"is_published": False}, format="json").status_code == 200
    assert calculate_cart_total(cart)["item_discount"] == Decimal("0")
    assert APIClient().get(PUBLIC + "winter-renamed/").status_code == 404
    assert client.patch(path, {"is_published": True}, format="json").status_code == 200
    assert client.delete(path).status_code == 204
    assert calculate_cart_total(cart)["item_discount"] == Decimal("0")


@pytest.mark.parametrize(
    "bad",
    [
        {"discount_enabled": True, "discount_value": "0"},
        {"discount_value": "101", "discount_type": "percentage"},
        {"starts_at": "2026-12-26T00:00:00Z", "ends_at": "2026-12-20T00:00:00Z"},
        {"is_published": True, "products": []},
    ],
)
def test_campaign_validation(bad):
    user = User.objects.create_superuser(email="gift-validation@example.test")
    client = APIClient()
    client.force_authenticate(user)
    data = {"title": "Gift page", "slug": "gift-page", **bad}
    assert client.post(ADMIN, data, format="json").status_code == 400
