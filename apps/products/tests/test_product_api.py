import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.roles import ADMIN_ROLE, CUSTOMER_ROLE, SELLER_ROLE
from apps.catalogue.models import (
    Attribute,
    AttributeValue,
    Category,
    CategoryAttribute,
    Unit,
)
from apps.common.media import can_access_media
from apps.common.models import MediaAsset
from apps.common.tests.factories import build_clean_media_asset
from apps.products.models import Product, ProductAuditEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def seller():
    user = get_user_model().objects.create_user(
        email="seller@example.com",
        password="Strong-test-password-123",
    )
    user.groups.add(Group.objects.get(name=SELLER_ROLE))
    return user


@pytest.fixture
def second_seller():
    user = get_user_model().objects.create_user(
        email="other-seller@example.com",
        password="Strong-test-password-123",
    )
    user.groups.add(Group.objects.get(name=SELLER_ROLE))
    return user


@pytest.fixture
def admin_user():
    user = get_user_model().objects.create_user(
        email="admin@example.com",
        password="Strong-test-password-123",
    )
    user.groups.add(Group.objects.get(name=ADMIN_ROLE))
    return user


@pytest.fixture
def customer():
    user = get_user_model().objects.create_user(
        email="customer@example.com",
        password="Strong-test-password-123",
    )
    user.groups.add(Group.objects.get(name=CUSTOMER_ROLE))
    return user


def authenticated_client(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def catalogue_schema():
    category = Category.objects.create(name="Fashion", slug="fashion")
    unit = Unit.objects.create(
        name="Piece",
        code="piece",
        symbol="pc",
        unit_type=Unit.UnitType.COUNT,
    )
    material = Attribute.objects.create(
        name="Material",
        code="material",
        data_type=Attribute.DataType.TEXT,
    )
    colour = Attribute.objects.create(
        name="Colour",
        code="colour",
        data_type=Attribute.DataType.COLOUR,
    )
    CategoryAttribute.objects.create(
        category=category,
        attribute=material,
        is_required=True,
    )
    CategoryAttribute.objects.create(
        category=category,
        attribute=colour,
        is_required=True,
        is_variant=True,
    )
    red = AttributeValue.objects.create(
        attribute=colour,
        value="red",
        label="Red",
    )
    return {
        "category": category,
        "unit": unit,
        "material": material,
        "colour": colour,
        "red": red,
    }


def product_payload(schema, **overrides):
    payload = {
        "category": str(schema["category"].id),
        "base_unit": str(schema["unit"].id),
        "name": "Cotton T-shirt",
        "slug": "cotton-t-shirt",
        "description": "A comfortable cotton T-shirt.",
        "minimum_quantity": "1",
        "quantity_step": "1",
    }
    payload.update(overrides)
    return payload


def create_product(client, schema, **overrides):
    return client.post(
        reverse("seller-products:product-list"),
        product_payload(schema, **overrides),
        format="json",
        REMOTE_ADDR="203.0.113.50",
    )


def complete_product(client, product_id, schema, seller):
    image = build_clean_media_asset(
        owner=seller,
        purpose=MediaAsset.Purpose.PRODUCT_IMAGE,
    )
    image_response = client.post(
        reverse("seller-products:product-image-list"),
        {
            "product": product_id,
            "asset": str(image.id),
            "is_primary": True,
        },
        format="json",
    )
    specification_response = client.post(
        reverse("seller-products:product-specification-list"),
        {
            "product": product_id,
            "attribute": str(schema["material"].id),
            "value": "Cotton",
        },
        format="json",
    )
    variant_response = client.post(
        reverse("seller-products:product-variant-list"),
        {
            "product": product_id,
            "title": "Red",
            "sku": f"TS-{product_id[:8]}-RED",
            "mrp": "1000.00",
            "selling_price": "800.00",
            "is_default": True,
            "attribute_values": [str(schema["red"].id)],
        },
        format="json",
    )
    assert image_response.status_code == 201, image_response.json()
    assert specification_response.status_code == 201
    assert variant_response.status_code == 201
    return variant_response.json()["data"]["id"]


def test_product_creation_requires_seller_and_records_ownership_audit(
    seller,
    customer,
    catalogue_schema,
):
    seller_client = authenticated_client(seller)
    customer_client = authenticated_client(customer)

    customer_response = create_product(customer_client, catalogue_schema)
    seller_response = create_product(seller_client, catalogue_schema)

    assert customer_response.status_code == 403
    assert seller_response.status_code == 201
    product = Product.objects.get()
    assert product.seller == seller
    assert product.status == Product.Status.DRAFT
    event = ProductAuditEvent.objects.get()
    assert event.action == ProductAuditEvent.Action.CREATE
    assert event.actor == seller
    assert event.requested_ip == "203.0.113.50"


def test_seller_cannot_view_or_mutate_another_sellers_product(
    seller,
    second_seller,
    catalogue_schema,
):
    product = Product.objects.create(
        seller=second_seller,
        category=catalogue_schema["category"],
        base_unit=catalogue_schema["unit"],
        name="Other product",
        slug="other-product",
        description="Owned by another seller.",
    )
    seller_client = authenticated_client(seller)

    list_response = seller_client.get(reverse("seller-products:product-list"))
    update_response = seller_client.patch(
        reverse("seller-products:product-detail", kwargs={"pk": product.id}),
        {"name": "Stolen"},
        format="json",
    )

    assert list_response.status_code == 200
    assert list_response.json()["data"]["count"] == 0
    assert update_response.status_code == 404


def test_unit_precision_is_validated_during_product_creation(
    seller,
    catalogue_schema,
):
    response = create_product(
        authenticated_client(seller),
        catalogue_schema,
        minimum_quantity="0.5",
        quantity_step="0.5",
    )

    assert response.status_code == 400
    assert "minimum_quantity" in response.json()["error"]["details"]


def test_variant_combination_endpoint_rejects_reversed_duplicate(
    seller,
    catalogue_schema,
):
    client = authenticated_client(seller)
    product_id = create_product(client, catalogue_schema).json()["data"]["id"]
    size = Attribute.objects.create(
        name="Size",
        code="size",
        data_type=Attribute.DataType.SIZE,
    )
    CategoryAttribute.objects.create(
        category=catalogue_schema["category"],
        attribute=size,
        is_variant=True,
    )
    medium = AttributeValue.objects.create(
        attribute=size,
        value="m",
    )
    url = reverse("seller-products:product-variant-list")
    base_payload = {
        "product": product_id,
        "mrp": "1000.00",
        "selling_price": "800.00",
    }
    first_response = client.post(
        url,
        {
            **base_payload,
            "sku": "TS-RED-M",
            "attribute_values": [
                str(catalogue_schema["red"].id),
                str(medium.id),
            ],
        },
        format="json",
    )
    duplicate_response = client.post(
        url,
        {
            **base_payload,
            "sku": "TS-M-RED",
            "attribute_values": [
                str(medium.id),
                str(catalogue_schema["red"].id),
            ],
        },
        format="json",
    )

    assert first_response.status_code == 201
    assert duplicate_response.status_code == 400


def test_seller_can_generate_cartesian_variant_combinations(
    seller,
    catalogue_schema,
):
    client = authenticated_client(seller)
    product_id = create_product(client, catalogue_schema).json()["data"]["id"]
    blue = AttributeValue.objects.create(
        attribute=catalogue_schema["colour"],
        value="blue",
        label="Blue",
    )
    size = Attribute.objects.create(
        name="Size",
        code="size",
        data_type=Attribute.DataType.SIZE,
    )
    CategoryAttribute.objects.create(
        category=catalogue_schema["category"],
        attribute=size,
        is_variant=True,
    )
    small = AttributeValue.objects.create(attribute=size, value="s", label="S")
    medium = AttributeValue.objects.create(attribute=size, value="m", label="M")

    response = client.post(
        reverse(
            "seller-products:product-generate-variant-combinations",
            kwargs={"pk": product_id},
        ),
        {
            "attribute_value_groups": [
                [str(catalogue_schema["red"].id), str(blue.id)],
                [str(small.id), str(medium.id)],
            ],
            "sku_prefix": "TS-GEN",
            "mrp": "1000.00",
            "selling_price": "800.00",
        },
        format="json",
    )

    assert response.status_code == 201
    variants = response.json()["data"]
    assert len(variants) == 4
    assert [variant["sku"] for variant in variants] == [
        "TS-GEN-001",
        "TS-GEN-002",
        "TS-GEN-003",
        "TS-GEN-004",
    ]
    assert sum(variant["is_default"] for variant in variants) == 1
    assert (
        len(
            {
                tuple(
                    sorted(
                        assignment["attribute_value"]
                        for assignment in variant["attributes"]
                    )
                )
                for variant in variants
            }
        )
        == 4
    )


def test_submission_requires_complete_category_schema(
    seller,
    catalogue_schema,
):
    client = authenticated_client(seller)
    product_id = create_product(client, catalogue_schema).json()["data"]["id"]

    response = client.post(
        reverse(
            "seller-products:product-submit",
            kwargs={"pk": product_id},
        ),
        format="json",
    )

    assert response.status_code == 400
    details = response.json()["error"]["details"]["product"]
    assert any("primary product image" in message for message in details)
    assert any("Material" in message for message in details)


def test_complete_product_can_be_submitted_approved_and_read_publicly(
    seller,
    admin_user,
    catalogue_schema,
    settings,
    tmp_path,
):
    seller_client = authenticated_client(seller)
    product_id = create_product(
        seller_client,
        catalogue_schema,
    ).json()["data"]["id"]
    complete_product(seller_client, product_id, catalogue_schema, seller)

    submit_response = seller_client.post(
        reverse(
            "seller-products:product-submit",
            kwargs={"pk": product_id},
        ),
        format="json",
    )
    pending_edit_response = seller_client.patch(
        reverse(
            "seller-products:product-detail",
            kwargs={"pk": product_id},
        ),
        {"name": "Changed while pending"},
        format="json",
    )
    admin_client = authenticated_client(admin_user)
    image = Product.objects.get(pk=product_id).images.select_related("asset").get()
    settings.PRIVATE_MEDIA_ROOT = tmp_path
    settings.MEDIA_STORAGE_BACKEND = "local"
    photo = tmp_path / image.asset.storage_key
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"scanned image")
    preview_url = reverse(
        "product-admin:product-preview-image",
        kwargs={"pk": product_id, "image_id": image.pk},
    )
    assert seller_client.get(preview_url).status_code == 403
    preview = admin_client.get(preview_url)
    assert preview.status_code == 200
    assert b"".join(preview.streaming_content) == b"scanned image"
    approve_response = admin_client.post(
        reverse(
            "product-admin:product-approve",
            kwargs={"pk": product_id},
        ),
        format="json",
    )
    public_response = APIClient().get(
        reverse("products:product-detail", kwargs={"pk": product_id})
    )

    assert submit_response.status_code == 200
    assert submit_response.json()["data"]["status"] == Product.Status.PENDING
    assert pending_edit_response.status_code == 403
    assert approve_response.status_code == 200
    assert approve_response.json()["data"]["status"] == Product.Status.APPROVED
    product_asset = MediaAsset.objects.get(
        claim_type="product_image",
        claim_id=public_response.json()["data"]["images"][0]["id"],
    )
    assert can_access_media(AnonymousUser(), product_asset)
    assert public_response.status_code == 200
    public_data = public_response.json()["data"]
    assert public_data["variants"][0]["attributes"][0]["value"] == "red"
    assert public_data["specifications"][0]["value"] == "Cotton"
    assert "seller_email" not in public_data
    # Events are ordered by created_at; back-to-back requests can share a
    # timestamp on coarse clocks (Windows), so compare the full history as a
    # multiset and pin only the boundary events that differ in time.
    expected_actions = [
        ProductAuditEvent.Action.APPROVE,
        ProductAuditEvent.Action.SUBMIT,
        ProductAuditEvent.Action.UPDATE,
        ProductAuditEvent.Action.UPDATE,
        ProductAuditEvent.Action.UPDATE,
        ProductAuditEvent.Action.CREATE,
    ]
    events = list(ProductAuditEvent.objects.values_list("action", "created_at"))
    assert sorted(action for action, _ in events) == sorted(expected_actions)
    times = {action: moment for action, moment in events}
    assert all(times["create"] <= moment for _, moment in events)
    assert all(times["approve"] >= moment for _, moment in events)


def test_admin_rejection_requires_reason_and_returns_product_to_seller(
    seller,
    admin_user,
    catalogue_schema,
):
    seller_client = authenticated_client(seller)
    product_id = create_product(
        seller_client,
        catalogue_schema,
    ).json()["data"]["id"]
    complete_product(seller_client, product_id, catalogue_schema, seller)
    seller_client.post(
        reverse("seller-products:product-submit", kwargs={"pk": product_id}),
        format="json",
    )
    admin_client = authenticated_client(admin_user)
    reject_url = reverse(
        "product-admin:product-reject",
        kwargs={"pk": product_id},
    )

    missing_reason_response = admin_client.post(reject_url, {}, format="json")
    reject_response = admin_client.post(
        reject_url,
        {"reason": "Improve the product description."},
        format="json",
    )
    edit_response = seller_client.patch(
        reverse("seller-products:product-detail", kwargs={"pk": product_id}),
        {"description": "An improved and complete product description."},
        format="json",
    )

    assert missing_reason_response.status_code == 400
    assert reject_response.status_code == 200
    assert reject_response.json()["data"]["status"] == Product.Status.REJECTED
    assert edit_response.status_code == 200


def test_draft_product_is_not_public(seller, catalogue_schema):
    seller_client = authenticated_client(seller)
    product_id = create_product(
        seller_client,
        catalogue_schema,
    ).json()["data"]["id"]

    response = APIClient().get(
        reverse("products:product-detail", kwargs={"pk": product_id})
    )

    assert response.status_code == 404
