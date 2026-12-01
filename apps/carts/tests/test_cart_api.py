from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.roles import CUSTOMER_ROLE
from apps.carts.models import Cart, CartItem
from apps.catalogue.models import Category, TaxCategory, Unit
from apps.inventory.models import Inventory, Warehouse
from apps.products.models import Product, ProductImage, ProductVariant
from apps.promotions.models import Coupon, DiscountType, Promotion

pytestmark = pytest.mark.django_db


@pytest.fixture
def cart_setup():
    seller = User.objects.create_user(
        email="cart-seller@example.com",
        password="Strong-test-password-123",
    )
    customer = User.objects.create_user(
        email="cart-customer@example.com",
        password="Strong-test-password-123",
    )
    customer.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    tax = TaxCategory.objects.create(
        name="Cart GST",
        code="cart-gst",
        rate="10.00",
    )
    category = Category.objects.create(
        name="Cart products",
        slug="cart-products",
        tax_category=tax,
    )
    unit = Unit.objects.create(
        name="Cart kilogram",
        code="cart-kilogram",
        symbol="kg",
        unit_type=Unit.UnitType.WEIGHT,
        allows_decimal=True,
        decimal_precision=2,
    )
    product = Product.objects.create(
        seller=seller,
        category=category,
        base_unit=unit,
        name="Cart product",
        slug="cart-product",
        description="Decimal cart product",
        minimum_quantity="0.500",
        maximum_quantity="20.000",
        quantity_step="0.250",
        status=Product.Status.APPROVED,
    )
    variant = ProductVariant.objects.create(
        product=product,
        sku="CART-001",
        mrp="120.00",
        selling_price="100.00",
        is_default=True,
    )
    warehouse = Warehouse.objects.create(
        seller=seller,
        name="Cart warehouse",
        code="cart-main",
        address_line_1="1 Cart Road",
        city="Jaipur",
        state="Rajasthan",
        postal_code="302001",
        country_code="IN",
        is_default=True,
    )
    Inventory.objects.create(
        warehouse=warehouse,
        variant=variant,
        on_hand_quantity="10.000",
    )
    return {
        "seller": seller,
        "customer": customer,
        "variant": variant,
    }


def create_guest(client):
    response = client.post("/api/v1/cart/session/")
    assert response.status_code == 201
    return response.json()["data"]["guest_token"]


def cart_headers(token):
    return {"HTTP_X_CART_TOKEN": token}


def test_cart_provides_variant_image_and_quantity_rules_for_compact_controls(
    cart_setup,
):
    variant = cart_setup["variant"]
    ProductImage.objects.create(
        product=variant.product,
        image_url="https://images.example.com/product.jpg",
        is_primary=True,
    )
    ProductImage.objects.create(
        product=variant.product,
        variant=variant,
        image_url="https://images.example.com/variant.jpg",
    )
    client = APIClient()
    token = create_guest(client)
    added = client.post(
        "/api/v1/cart/items/",
        {"variant": str(variant.id), "quantity": "0.500"},
        format="json",
        **cart_headers(token),
    )
    assert added.status_code == 201
    summary = client.get("/api/v1/cart/", **cart_headers(token))
    item = summary.json()["data"]["items"][0]
    assert item["image_url"] == "https://images.example.com/variant.jpg"
    assert item["minimum_quantity"] == "0.500"
    assert item["quantity_step"] == "0.250"
    assert item["maximum_quantity"] == "20.000"


def test_guest_token_is_opaque_private_and_prices_are_backend_owned(cart_setup):
    client = APIClient()
    token = create_guest(client)
    other_token = create_guest(client)
    variant = cart_setup["variant"]

    added = client.post(
        "/api/v1/cart/items/",
        {
            "variant": str(variant.id),
            "quantity": "2.000",
            "unit_price": "0.01",
        },
        format="json",
        **cart_headers(token),
    )
    assert added.status_code == 400
    added = client.post(
        "/api/v1/cart/items/",
        {"variant": str(variant.id), "quantity": "2.000"},
        format="json",
        **cart_headers(token),
    )
    summary = client.get("/api/v1/cart/", **cart_headers(token))
    other_summary = client.get("/api/v1/cart/", **cart_headers(other_token))

    assert added.status_code == 201
    assert summary.status_code == 200
    assert summary.json()["data"]["pricing"]["subtotal"] == "200.00"
    assert other_summary.json()["data"]["items"] == []
    cart = Cart.objects.get(items__variant=variant)
    assert cart.guest_token_hash != token
    assert len(cart.guest_token_hash) == 64


def test_quantity_step_stock_and_saved_for_later_are_validated(cart_setup):
    client = APIClient()
    token = create_guest(client)
    variant_id = str(cart_setup["variant"].id)

    bad_step = client.post(
        "/api/v1/cart/items/",
        {"variant": variant_id, "quantity": "0.600"},
        format="json",
        **cart_headers(token),
    )
    oversell = client.post(
        "/api/v1/cart/items/",
        {"variant": variant_id, "quantity": "10.250"},
        format="json",
        **cart_headers(token),
    )
    saved = client.post(
        "/api/v1/cart/items/",
        {
            "variant": variant_id,
            "quantity": "10.250",
            "saved_for_later": True,
        },
        format="json",
        **cart_headers(token),
    )

    assert bad_step.status_code == 400
    assert oversell.status_code == 400
    assert saved.status_code == 201
    assert saved.json()["data"]["saved_for_later"] is True


def test_promotions_coupon_and_tax_are_calculated_exactly(cart_setup):
    Promotion.objects.create(
        name="Ten percent automatic",
        discount_type=DiscountType.PERCENTAGE,
        value="10.00",
        scope=Promotion.Scope.ALL,
    )
    Coupon.objects.create(
        code="save10",
        name="Save ten",
        discount_type=DiscountType.FIXED,
        value="10.00",
        minimum_order_amount="100.00",
    )
    client = APIClient()
    token = create_guest(client)
    client.post(
        "/api/v1/cart/items/",
        {
            "variant": str(cart_setup["variant"].id),
            "quantity": "2.000",
        },
        format="json",
        **cart_headers(token),
    )

    response = client.post(
        "/api/v1/cart/coupon/",
        {"code": "SAVE10"},
        format="json",
        **cart_headers(token),
    )

    assert response.status_code == 200
    pricing = response.json()["data"]["pricing"]
    assert pricing == {
        "currency": "INR",
        "subtotal": "200.00",
        "item_discount": "20.00",
        "coupon_discount": "10.00",
        "total_discount": "30.00",
        "tax": "17.00",
        "grand_total": "187.00",
        "lines": [
            {
                "item_id": response.json()["data"]["items"][0]["id"],
                "unit_price": "100.00",
                "subtotal": "200.00",
                "promotion_discount": "20.00",
                "coupon_discount": "10.00",
                "tax": "17.00",
                "total": "187.00",
                "applied_promotions": [
                    {
                        "id": str(Promotion.objects.get().id),
                        "name": "Ten percent automatic",
                        "amount": "20.00",
                    }
                ],
            }
        ],
    }


def test_invalid_coupon_does_not_replace_existing_cart_coupon(cart_setup):
    valid = Coupon.objects.create(
        code="VALID",
        name="Valid",
        discount_type=DiscountType.FIXED,
        value="5.00",
    )
    Coupon.objects.create(
        code="TOO-MUCH",
        name="Requires more",
        discount_type=DiscountType.FIXED,
        value="10.00",
        minimum_order_amount="500.00",
    )
    client = APIClient()
    token = create_guest(client)
    client.post(
        "/api/v1/cart/items/",
        {
            "variant": str(cart_setup["variant"].id),
            "quantity": "1.000",
        },
        format="json",
        **cart_headers(token),
    )
    client.post(
        "/api/v1/cart/coupon/",
        {"code": valid.code},
        format="json",
        **cart_headers(token),
    )

    invalid = client.post(
        "/api/v1/cart/coupon/",
        {"code": "TOO-MUCH"},
        format="json",
        **cart_headers(token),
    )

    assert invalid.status_code == 400
    assert Cart.objects.get(guest_token_hash__isnull=False).coupon == valid


def test_scoped_promotion_schedule_and_discount_cap(cart_setup):
    future = Promotion.objects.create(
        name="Future discount",
        discount_type=DiscountType.FIXED,
        value="99.00",
        scope=Promotion.Scope.ALL,
        starts_at=timezone.now() + timedelta(days=1),
        priority=1,
    )
    capped = Promotion.objects.create(
        name="Capped category offer",
        discount_type=DiscountType.PERCENTAGE,
        value="50.00",
        maximum_discount="15.00",
        scope=Promotion.Scope.CATEGORY,
        priority=2,
    )
    capped.categories.add(cart_setup["variant"].product.category)
    assert future.starts_at is not None
    client = APIClient()
    token = create_guest(client)
    client.post(
        "/api/v1/cart/items/",
        {
            "variant": str(cart_setup["variant"].id),
            "quantity": "1.000",
        },
        format="json",
        **cart_headers(token),
    )

    response = client.get("/api/v1/cart/", **cart_headers(token))

    pricing = response.json()["data"]["pricing"]
    assert pricing["subtotal"] == "100.00"
    assert pricing["item_discount"] == "15.00"
    assert pricing["tax"] == "8.50"
    assert pricing["grand_total"] == "93.50"


def test_guest_cart_merges_quantities_once_into_customer_cart(cart_setup):
    client = APIClient()
    guest_token = create_guest(client)
    variant_id = str(cart_setup["variant"].id)
    client.post(
        "/api/v1/cart/items/",
        {"variant": variant_id, "quantity": "1.000"},
        format="json",
        **cart_headers(guest_token),
    )

    client.force_authenticate(cart_setup["customer"])
    client.post("/api/v1/cart/session/")
    client.post(
        "/api/v1/cart/items/",
        {"variant": variant_id, "quantity": "2.000"},
        format="json",
    )
    merged = client.post(
        "/api/v1/cart/merge/",
        {"guest_token": guest_token},
        format="json",
    )
    repeated = client.post(
        "/api/v1/cart/merge/",
        {"guest_token": guest_token},
        format="json",
    )

    assert merged.status_code == 200
    assert merged.json()["data"]["items"][0]["quantity"] == "3.000"
    assert repeated.status_code == 404
    assert CartItem.objects.get(cart__user=cart_setup["customer"]).quantity == Decimal(
        "3.000"
    )
    guest = Cart.objects.get(status=Cart.Status.MERGED)
    assert guest.guest_token_hash is None


def test_failed_merge_rolls_back_both_carts(cart_setup):
    client = APIClient()
    guest_token = create_guest(client)
    variant_id = str(cart_setup["variant"].id)
    client.post(
        "/api/v1/cart/items/",
        {"variant": variant_id, "quantity": "6.000"},
        format="json",
        **cart_headers(guest_token),
    )
    client.force_authenticate(cart_setup["customer"])
    client.post(
        "/api/v1/cart/items/",
        {"variant": variant_id, "quantity": "5.000"},
        format="json",
    )

    response = client.post(
        "/api/v1/cart/merge/",
        {"guest_token": guest_token},
        format="json",
    )

    assert response.status_code == 400
    assert Cart.objects.filter(status=Cart.Status.ACTIVE).count() == 2
    assert sorted(CartItem.objects.values_list("quantity", flat=True)) == [
        Decimal("5.000"),
        Decimal("6.000"),
    ]


def test_cart_refresh_revalidates_price_and_live_stock(cart_setup):
    client = APIClient()
    token = create_guest(client)
    client.post(
        "/api/v1/cart/items/",
        {
            "variant": str(cart_setup["variant"].id),
            "quantity": "2.000",
        },
        format="json",
        **cart_headers(token),
    )
    cart_setup["variant"].selling_price = Decimal("80.00")
    cart_setup["variant"].save(update_fields=("selling_price",))

    refreshed = client.get("/api/v1/cart/", **cart_headers(token))
    assert refreshed.json()["data"]["pricing"]["subtotal"] == "160.00"

    inventory = Inventory.objects.get(variant=cart_setup["variant"])
    inventory.on_hand_quantity = Decimal("1.000")
    inventory.save(update_fields=("on_hand_quantity",))
    unavailable = client.get("/api/v1/cart/", **cart_headers(token))
    assert unavailable.status_code == 400


def test_authenticated_non_customer_cannot_use_customer_cart(cart_setup):
    client = APIClient()
    client.force_authenticate(cart_setup["seller"])

    response = client.post("/api/v1/cart/session/")

    assert response.status_code == 403
    assert not Cart.objects.filter(user=cart_setup["seller"]).exists()
