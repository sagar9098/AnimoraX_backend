from datetime import time
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.carts.services.pricing import (
    CouponInvalid,
    active_promotions,
    validate_coupon,
)
from apps.marketplace.models import (
    BusinessSettings,
    DigitalCreator,
)
from apps.orders.tests.factories import build_order_setup
from apps.promotions.models import Coupon, Promotion

pytestmark = pytest.mark.django_db


def test_digital_metadata_cannot_reference_another_store_creator():
    data = build_order_setup()
    creator = DigitalCreator.objects.create(
        seller=data["sellers"][1], name="Other creator"
    )
    product = data["variants"][0].product
    client = APIClient()
    client.force_authenticate(product.seller)
    payload = {
        "product": str(product.pk),
        "authors": [str(creator.pk)],
        "isbn": "978-1234567890",
    }
    response = client.post(
        "/api/v1/seller/marketplace/digital-metadata/", payload, format="json"
    )
    assert response.status_code == 400, response.data
    client.force_authenticate(data["sellers"][1])
    assert (
        client.post(
            "/api/v1/seller/marketplace/digital-metadata/", payload, format="json"
        ).status_code
        == 403
    )


def test_targeted_coupon_and_seller_cost_bearer_are_enforced():
    data = build_order_setup()
    coupon = Coupon.objects.create(
        name="Private coupon",
        code="PRIVATE",
        discount_type="fixed",
        value=10,
        customer=data["customer"],
    )
    assert validate_coupon(coupon, Decimal(100), data["customer"]) is None
    with pytest.raises(CouponInvalid):
        validate_coupon(coupon, Decimal(100), data["sellers"][0])
    client = APIClient()
    client.force_authenticate(data["sellers"][0])
    response = client.post(
        "/api/v1/seller/marketplace/coupons/",
        {
            "name": "Seller discount",
            "code": "SELLER",
            "discount_type": "fixed",
            "value": "10",
            "cost_bearer": "platform",
        },
        format="json",
    )
    assert response.status_code == 400, response.data


def test_daily_clearance_window_and_placement_controls():
    config, _ = BusinessSettings.objects.get_or_create(pk=1)
    config.clearance_enabled = True
    config.save()
    now = timezone.localtime(timezone.now())
    offer = Promotion.objects.create(
        name="Night sale",
        kind="clearance",
        discount_type="percentage",
        value=10,
        daily_start=time(22),
        daily_end=time(2),
        show_on_home=True,
    )
    assert (
        active_promotions(now.replace(hour=23, minute=0)).filter(pk=offer.pk).exists()
    )
    assert active_promotions(now.replace(hour=1, minute=0)).filter(pk=offer.pk).exists()
    assert (
        not active_promotions(now.replace(hour=12, minute=0))
        .filter(pk=offer.pk)
        .exists()
    )
