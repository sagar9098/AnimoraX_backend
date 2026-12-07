from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import CUSTOMER_ROLE
from apps.catalogue.models import Category, Unit
from apps.inventory.models import Inventory, Warehouse
from apps.products.models import Product, ProductImage, ProductVariant
from apps.storefront.models import HomepageSection, RecentlyViewed, WishlistItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def storefront_setup():
    seller = User.objects.create_user(
        email="storefront-seller@example.com",
        password="Strong-test-password-123",
    )
    customer = User.objects.create_user(
        email="storefront-customer@example.com",
        password="Strong-test-password-123",
    )
    customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    other_customer = User.objects.create_user(
        email="other-storefront-customer@example.com",
        password="Strong-test-password-123",
    )
    other_customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    category = Category.objects.create(name="Storefront", slug="storefront")
    unit = Unit.objects.create(
        name="Storefront piece",
        code="storefront-piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
    )
    approved = Product.objects.create(
        seller=seller,
        category=category,
        base_unit=unit,
        name="Public product",
        slug="public-product",
        description="Approved storefront product",
        status=Product.Status.APPROVED,
    )
    draft = Product.objects.create(
        seller=seller,
        category=category,
        base_unit=unit,
        name="Draft product",
        slug="draft-product",
        description="Private product",
    )
    variant = ProductVariant.objects.create(
        product=approved,
        sku="STORE-001",
        mrp="120.00",
        selling_price="100.00",
        is_default=True,
    )
    other_variant = ProductVariant.objects.create(
        product=draft,
        sku="STORE-DRAFT",
        mrp="80.00",
        selling_price="70.00",
        is_default=True,
    )
    ProductImage.objects.create(
        product=approved,
        image_url="https://cdn.example.com/storefront.jpg",
        is_primary=True,
    )
    warehouse = Warehouse.objects.create(
        seller=seller,
        name="Storefront warehouse",
        code="storefront-main",
        address_line_1="1 Storefront Road",
        city="Jaipur",
        state="Rajasthan",
        postal_code="302001",
        country_code="IN",
        is_default=True,
    )
    Inventory.objects.create(
        warehouse=warehouse,
        variant=variant,
        on_hand_quantity="9.000",
        reserved_quantity="2.000",
    )
    client = APIClient()
    client.force_authenticate(customer)
    return {
        "client": client,
        "customer": customer,
        "other_customer": other_customer,
        "approved": approved,
        "draft": draft,
        "variant": variant,
        "other_variant": other_variant,
    }


def test_homepage_filters_schedule_platform_and_audience(storefront_setup):
    now = timezone.now()
    public = HomepageSection.objects.create(
        section_type=HomepageSection.Type.HERO_SLIDER,
        title="Public hero",
        platform=HomepageSection.Platform.ALL,
        audience=HomepageSection.Audience.ALL,
    )
    customer = HomepageSection.objects.create(
        section_type=HomepageSection.Type.PRODUCT_GRID,
        title="For customers",
        platform=HomepageSection.Platform.WEB,
        audience=HomepageSection.Audience.CUSTOMER,
    )
    HomepageSection.objects.create(
        section_type=HomepageSection.Type.CUSTOM,
        title="Expired",
        ends_at=now - timedelta(seconds=1),
    )
    HomepageSection.objects.create(
        section_type=HomepageSection.Type.CUSTOM,
        title="Mobile only",
        platform=HomepageSection.Platform.MOBILE,
    )

    response = storefront_setup["client"].get(
        "/api/v1/storefront/homepage-sections/?platform=web"
    )

    assert response.status_code == 200
    response_ids = {row["id"] for row in response.data["data"]}
    assert {str(public.id), str(customer.id)} <= response_ids
    response_titles = {row["title"] for row in response.data["data"]}
    assert "Expired" not in response_titles
    assert "Mobile only" not in response_titles

    guest = APIClient().get("/api/v1/storefront/homepage-sections/?platform=web")
    guest_titles = {row["title"] for row in guest.data["data"]}
    assert "Public hero" in guest_titles
    assert "For customers" not in guest_titles


def test_homepage_rejects_unknown_platform(storefront_setup):
    response = storefront_setup["client"].get(
        "/api/v1/storefront/homepage-sections/?platform=television"
    )

    assert response.status_code == 400


def test_homepage_resolves_product_sources(storefront_setup):
    HomepageSection.objects.create(
        section_type=HomepageSection.Type.PRODUCT_GRID,
        title="Storefront picks",
        content_source={
            "category_slug": storefront_setup["approved"].category.slug,
            "ordering": "name",
        },
        item_limit=4,
    )

    response = APIClient().get("/api/v1/storefront/homepage-sections/?platform=web")

    assert response.status_code == 200
    section = next(
        row for row in response.data["data"] if row["title"] == "Storefront picks"
    )
    assert [item["id"] for item in section["resolved_items"]] == [
        str(storefront_setup["approved"].id)
    ]
    assert section["resolved_items"][0]["minimum_price"] == Decimal("100.00")


def test_homepage_stock_query_count_does_not_grow_with_cards(
    storefront_setup, django_assert_num_queries
):
    from apps.storefront.serializers import HomepageSectionSerializer

    product = storefront_setup["approved"]
    variant = storefront_setup["variant"]
    balance = Inventory.objects.get(variant=variant)
    section = HomepageSection.objects.create(
        section_type=HomepageSection.Type.PRODUCT_GRID,
        title="Stock query budget",
        content_source={"category_slug": product.category.slug},
        item_limit=20,
    )

    def cards():
        # Products + images + active variants + their active-warehouse inventory.
        with django_assert_num_queries(4):
            return HomepageSectionSerializer(section).data["resolved_items"]

    first = cards()[0]
    assert first["available_quantity"] == Decimal("7.000")
    assert first["is_in_stock"] is True
    for index in range(6):
        extra = Product.objects.create(
            seller=product.seller,
            category=product.category,
            base_unit=product.base_unit,
            name=f"Extra {index}",
            slug=f"extra-{index}",
            description="Stock query budget product",
            status=Product.Status.APPROVED,
        )
        extra_variant = ProductVariant.objects.create(
            product=extra, sku=f"QUERY-{index}", mrp=120, selling_price=100
        )
        Inventory.objects.create(
            warehouse=balance.warehouse,
            variant=extra_variant,
            on_hand_quantity=0,
            allow_backorder=index == 0,
        )
    result = cards()
    assert len(result) == 7
    by_name = {row["name"]: row for row in result}
    assert by_name["Extra 0"]["is_in_stock"] is True
    assert by_name["Extra 1"]["is_in_stock"] is False
    balance.on_hand_quantity = balance.reserved_quantity
    balance.save()
    assert (
        next(row for row in cards() if row["id"] == str(product.id))["is_in_stock"]
        is False
    )
    balance.warehouse.is_active = False
    balance.warehouse.save()
    assert all(not row["is_in_stock"] for row in cards())


def test_wishlist_is_idempotent_private_and_stock_aware(storefront_setup):
    client = storefront_setup["client"]
    product = storefront_setup["approved"]
    variant = storefront_setup["variant"]

    first = client.post(
        "/api/v1/storefront/wishlist-items/",
        {
            "product": str(product.id),
            "preferred_variant": str(variant.id),
        },
    )
    repeated = client.post(
        "/api/v1/storefront/wishlist-items/",
        {
            "product": str(product.id),
            "preferred_variant": str(variant.id),
        },
    )

    assert first.status_code == 201
    assert repeated.status_code == 200
    assert first.data["data"]["id"] == repeated.data["data"]["id"]
    card = first.data["data"]["product_detail"]
    assert card["minimum_price"] == Decimal("100.00")
    assert card["available_quantity"] == Decimal("7.000")
    assert card["is_in_stock"] is True
    assert WishlistItem.objects.count() == 1

    client.force_authenticate(storefront_setup["other_customer"])
    other_list = client.get("/api/v1/storefront/wishlist-items/")
    assert other_list.data["data"]["count"] == 0


def test_wishlist_rejects_draft_and_mismatched_variant(storefront_setup):
    client = storefront_setup["client"]
    draft_response = client.post(
        "/api/v1/storefront/wishlist-items/",
        {"product": str(storefront_setup["draft"].id)},
    )
    mismatch_response = client.post(
        "/api/v1/storefront/wishlist-items/",
        {
            "product": str(storefront_setup["approved"].id),
            "preferred_variant": str(storefront_setup["other_variant"].id),
        },
    )

    assert draft_response.status_code == 400
    assert mismatch_response.status_code == 400
    assert WishlistItem.objects.count() == 0


def test_recently_viewed_is_idempotent_and_customer_private(storefront_setup):
    client = storefront_setup["client"]
    product = storefront_setup["approved"]

    first = client.post(
        "/api/v1/storefront/recently-viewed/",
        {"product": str(product.id)},
    )
    repeated = client.post(
        "/api/v1/storefront/recently-viewed/",
        {"product": str(product.id)},
    )

    assert first.status_code == 201
    assert repeated.status_code == 200
    assert first.data["data"]["id"] == repeated.data["data"]["id"]
    assert RecentlyViewed.objects.count() == 1

    client.force_authenticate(storefront_setup["other_customer"])
    response = client.get("/api/v1/storefront/recently-viewed/")
    assert response.data["data"]["count"] == 0


def test_recently_viewed_rejects_unapproved_products(storefront_setup):
    response = storefront_setup["client"].post(
        "/api/v1/storefront/recently-viewed/",
        {"product": str(storefront_setup["draft"].id)},
    )

    assert response.status_code == 400
    assert RecentlyViewed.objects.count() == 0
