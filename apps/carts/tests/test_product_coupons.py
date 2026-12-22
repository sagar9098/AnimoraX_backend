from decimal import Decimal
from types import SimpleNamespace

import pytest
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.carts.services.pricing import CouponInvalid, calculate_cart_total
from apps.carts.views import CartCouponView, CartDetailView
from apps.marketplace.serializers import CouponSerializer, SellerCouponSerializer
from apps.orders.tests.factories import build_order_setup
from apps.promotions.models import Coupon

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    data = build_order_setup()
    coupon = Coupon.objects.create(
        code="SELECT10",
        name="Selected products",
        discount_type="percentage",
        value=10,
        product_scope="selected",
    )
    coupon.products.add(data["variants"][0].product)
    data["cart"].coupon = coupon
    data["cart"].save(update_fields=["coupon"])
    return data, coupon


def test_percentage_applies_only_to_selected_lines_in_mixed_cart(setup):
    data, _ = setup
    result = calculate_cart_total(data["cart"])
    assert result["subtotal"] == Decimal("250")
    assert result["coupon_discount"] == Decimal("20")
    by_product = {line["item"].variant.product_id: line for line in result["lines"]}
    assert by_product[data["variants"][1].product_id]["coupon_discount"] == 0
    assert result["coupon_policy"]["product_scope"] == "selected"


def test_fixed_discount_cannot_exceed_selected_product_subtotal(setup):
    data, coupon = setup
    coupon.discount_type, coupon.value = "fixed", 500
    coupon.save()
    assert calculate_cart_total(data["cart"])["coupon_discount"] == Decimal("200")


def test_maximum_discount_still_caps_selected_products(setup):
    data, coupon = setup
    coupon.maximum_discount = 7
    coupon.save()
    assert calculate_cart_total(data["cart"])["coupon_discount"] == Decimal("7")


def test_minimum_purchase_excludes_unselected_cart_value(setup):
    data, coupon = setup
    coupon.minimum_order_amount = 225
    coupon.save()
    with pytest.raises(CouponInvalid, match="minimum order amount"):
        calculate_cart_total(data["cart"])


def test_selected_coupon_with_empty_target_set_fails_closed(setup):
    data, coupon = setup
    coupon.products.clear()
    with pytest.raises(CouponInvalid, match="selected products"):
        calculate_cart_total(data["cart"])


def test_seller_ownership_intersects_product_selection_at_pricing(setup):
    data, coupon = setup
    coupon.seller = data["sellers"][1]
    coupon.save()
    with pytest.raises(CouponInvalid, match="selected products"):
        calculate_cart_total(data["cart"])


def test_existing_unrestricted_coupon_still_discounts_full_eligible_cart(setup):
    data, coupon = setup
    coupon.product_scope = "all"
    coupon.save()
    assert calculate_cart_total(data["cart"])["coupon_discount"] == Decimal("25")


def test_seller_cannot_create_coupon_targeting_another_sellers_product(setup):
    data, _ = setup
    serializer = SellerCouponSerializer(
        data={
            "name": "Foreign product",
            "code": "FOREIGN",
            "discount_type": "fixed",
            "value": "5",
            "product_scope": "selected",
            "products": [str(data["variants"][1].product_id)],
        },
        context={"request": SimpleNamespace(user=data["sellers"][0])},
    )
    assert not serializer.is_valid()
    assert "products" in serializer.errors


def test_seller_can_create_coupon_with_own_products(setup):
    data, _ = setup
    serializer = SellerCouponSerializer(
        data={
            "name": "Own product",
            "code": "OWN",
            "discount_type": "fixed",
            "value": "5",
            "product_scope": "selected",
            "products": [str(data["variants"][0].product_id)],
        },
        context={"request": SimpleNamespace(user=data["sellers"][0])},
    )
    assert serializer.is_valid(), serializer.errors
    coupon = serializer.save()
    assert coupon.seller_id == data["sellers"][0].pk
    assert list(coupon.products.all()) == [data["variants"][0].product]


def test_selected_coupon_rejects_shipping_and_empty_product_selection(setup):
    _, coupon = setup
    shipping = CouponSerializer(coupon, data={"applies_to": "shipping"}, partial=True)
    assert not shipping.is_valid()
    assert "product_scope" in shipping.errors
    empty = CouponSerializer(coupon, data={"products": []}, partial=True)
    assert not empty.is_valid()
    assert "products" in empty.errors


def test_switching_back_to_all_products_clears_old_targets(setup):
    _, coupon = setup
    serializer = CouponSerializer(coupon, data={"product_scope": "all"}, partial=True)
    assert serializer.is_valid(), serializer.errors
    serializer.save()
    assert not coupon.products.exists()


def test_invalid_apply_does_not_replace_previously_saved_coupon(setup):
    data, coupon = setup
    old = Coupon.objects.create(code="OLD", name="Old", discount_type="fixed", value=1)
    data["cart"].coupon = old
    data["cart"].save(update_fields=["coupon"])
    coupon.minimum_order_amount = 225
    coupon.save()
    request = APIRequestFactory().post(
        "/api/v1/cart/coupon/", {"code": coupon.code}, format="json"
    )
    force_authenticate(request, user=data["customer"])
    response = CartCouponView.as_view()(request)
    assert response.status_code == 400
    data["cart"].refresh_from_db()
    assert data["cart"].coupon_id == old.pk


def test_cart_remains_readable_when_last_selected_product_is_removed(setup):
    data, _ = setup
    data["cart"].items.filter(variant=data["variants"][0]).delete()
    request = APIRequestFactory().get("/api/v1/cart/")
    force_authenticate(request, user=data["customer"])
    response = CartDetailView.as_view()(request)
    assert response.status_code == 200, response.data
    assert response.data["data"]["coupon"] is None
    data["cart"].refresh_from_db()
    assert data["cart"].coupon_id is None
