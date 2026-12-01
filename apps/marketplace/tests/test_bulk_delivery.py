import csv
import io
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.marketplace.models import BusinessSettings, DeliveryAssignment
from apps.orders.tests.factories import build_order_setup
from apps.products.models import Product
from apps.shipping.tests.test_shipment_flow import pack_and_ship, shipment_setup  # noqa: F401

pytestmark = pytest.mark.django_db


def client(user):
    result = APIClient()
    result.force_authenticate(user)
    return result


def upload(data, **changes):
    row = {
        "product_slug": "imported-shirt",
        "name": "Imported shirt",
        "category_slug": "order-products",
        "unit_code": "order-piece",
        "description": "A comfortable everyday shirt",
        "sku": "CSV-SHIRT",
        "mrp": "100.00",
        "selling_price": "80.00",
    }
    row.update(changes)
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(row))
    writer.writeheader()
    writer.writerow(row)
    return SimpleUploadedFile("catalogue.csv", stream.getvalue().encode(), "text/csv")


def test_csv_preview_commit_retry_and_store_isolation():
    data = build_order_setup()
    seller = client(data["sellers"][0])
    url = "/api/v1/seller/marketplace/catalogue/import/"
    preview = seller.post(url, {"file": upload(data)}, format="multipart")
    assert preview.status_code == 200, preview.data
    assert not Product.objects.filter(slug="imported-shirt").exists()
    for _ in range(2):
        result = seller.post(
            url,
            {"file": upload(data), "commit": "true", "idempotency_key": "csv-1"},
            format="multipart",
        )
        assert result.status_code in (200, 201), result.data
    assert Product.objects.filter(slug="imported-shirt").count() == 1
    result = seller.post(
        url,
        {"file": upload(data, seller_email=data["sellers"][1].email)},
        format="multipart",
    )
    assert result.status_code == 400


def test_csv_invalid_price_has_no_writes():
    data = build_order_setup()
    result = client(data["sellers"][0]).post(
        "/api/v1/seller/marketplace/catalogue/import/",
        {
            "file": upload(data, selling_price="NaN"),
            "commit": "true",
            "idempotency_key": "bad",
        },
        format="multipart",
    )
    assert result.status_code == 400
    assert not Product.objects.filter(slug="imported-shirt").exists()


def test_product_video_rejects_arbitrary_embed_urls():
    from apps.products.serializers import SellerProductSerializer

    data = build_order_setup()
    product = data["variants"][0].product
    form = SellerProductSerializer(
        product, data={"youtube_video_id": "https://example.com/embed"}, partial=True
    )
    assert not form.is_valid()
    form = SellerProductSerializer(
        product, data={"youtube_video_id": "Abcd1234_-Z"}, partial=True
    )
    assert form.is_valid(), form.errors


@pytest.fixture
def delivery_data(request):
    data = request.getfixturevalue("shipment_setup")
    BusinessSettings.objects.update_or_create(
        pk=1,
        defaults={
            "delivery_staff_enabled": True,
            "delivery_fee_per_order": "25.00",
            "delivery_minimum_withdrawal": "10.00",
        },
    )
    staff = User.objects.create_user(email="driver@example.com", password="test-driver")
    staff.groups.add(Group.objects.get_or_create(name="delivery_partner")[0])
    admin = User.objects.create_superuser(
        email="dispatch@example.com", password="test-admin"
    )
    response = pack_and_ship(data)
    assert response.status_code == 201, response.data
    data.update(
        staff=staff,
        staff_client=client(staff),
        admin_client=client(admin),
        shipment=response.data["data"]["id"],
    )
    return data


def test_assignment_is_private_and_cod_confirmation_required(delivery_data):
    data = delivery_data
    result = data["admin_client"].post(
        "/api/v1/admin/marketplace/delivery-assignments/assign/",
        {
            "shipment": data["shipment"],
            "staff": str(data["staff"].id),
            "note": "Dispatch assignment",
        },
        format="json",
    )
    assert result.status_code == 200, result.data
    assignment = DeliveryAssignment.objects.get(shipment_id=data["shipment"])
    other = User.objects.create_user(
        email="driver2@example.com", password="test-driver"
    )
    other.groups.add(Group.objects.get(name="delivery_partner"))
    url = f"/api/v1/delivery/assignments/{assignment.id}/"
    assert client(other).get(url).status_code == 404
    assert (
        data["staff_client"]
        .post(url + "complete/", {"cash_collected": False}, format="json")
        .status_code
        == 400
    )
    for target in ("picked_up", "out_for_delivery"):
        response = data["staff_client"].post(
            url + "progress/",
            {"status": target, "note": "Delivery progress"},
            format="json",
        )
        assert response.status_code == 200, response.data
    from apps.shipping.models import Shipment

    Shipment.objects.filter(pk=data["shipment"]).update(
        delivery_verification_required=True
    )
    issued = data["client"].post(
        f"/api/v1/shipping/shipments/{data['shipment']}/delivery-code/",
        {},
        format="json",
    )
    assert issued.status_code == 200, issued.data
    for _ in range(2):
        completed = data["staff_client"].post(
            url + "complete/",
            {"cash_collected": True, "code": issued.data["data"]["code"]},
            format="json",
        )
        assert completed.status_code == 200, completed.data
    balance = data["staff_client"].get("/api/v1/delivery/balance/").data["data"]
    assert Decimal(balance["earned"]) == Decimal("25.00")
    payout_url = "/api/v1/delivery/withdrawals/"
    for _ in range(2):
        payout = data["staff_client"].post(
            payout_url,
            {
                "amount": "20.00",
                "account_details": "Verified bank account",
                "idempotency_key": "driver-payout-1",
            },
            format="json",
        )
        assert payout.status_code in (200, 201), payout.data
    excess = data["staff_client"].post(
        payout_url,
        {
            "amount": "20.00",
            "account_details": "Verified bank account",
            "idempotency_key": "driver-payout-2",
        },
        format="json",
    )
    assert excess.status_code == 400
    receipt_url = "/api/v1/admin/marketplace/delivery-remittances/"
    for _ in range(2):
        receipt = data["admin_client"].post(
            receipt_url,
            {
                "staff": str(data["staff"].id),
                "amount": str(assignment.cash_due),
                "reference": "CASH-RECEIPT-1",
                "note": "Cash counted and received",
            },
            format="json",
        )
        assert receipt.status_code in (200, 201), receipt.data
    assert (
        data["staff_client"]
        .post(
            url + "progress/", {"status": "delivered", "note": "Bypass"}, format="json"
        )
        .status_code
        == 400
    )
