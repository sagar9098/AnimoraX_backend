import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from apps.accounts.models import SellerProfile, User
from apps.accounts.roles import SELLER_ROLE
from apps.common.models import MediaAsset
from apps.common.tests.factories import build_clean_media_asset

pytestmark = pytest.mark.django_db


@pytest.fixture
def seller_profile_setup():
    seller = User.objects.create_user(
        email="profile-seller@example.com",
        password="Strong-test-password-123",
    )
    seller.groups.add(Group.objects.get(name=SELLER_ROLE))
    outsider = User.objects.create_user(
        email="profile-outsider@example.com",
        password="Strong-test-password-123",
    )
    admin = User.objects.create_superuser(
        email="profile-admin@example.com",
        password="Strong-test-password-123",
    )
    return {"seller": seller, "outsider": outsider, "admin": admin}


def profile_payload(seller):
    asset = build_clean_media_asset(
        owner=seller,
        purpose=MediaAsset.Purpose.SELLER_KYC,
        original_name="north-star.pdf",
        content_type="application/pdf",
    )
    return {
        "store_name": "North Star Goods",
        "store_slug": "north-star-goods",
        "description": "Practical goods from a verified independent seller.",
        "legal_name": "North Star Goods Private Limited",
        "tax_identifier": "GSTIN-TEST-123",
        "support_email": "support@northstar.example",
        "support_mobile": "+919876543211",
        "kyc_document_asset": str(asset.id),
    }


def test_seller_creates_profile_and_submits_kyc(seller_profile_setup):
    client = APIClient()
    client.force_authenticate(seller_profile_setup["seller"])

    empty = client.get("/api/v1/auth/seller-profile/")
    created = client.patch(
        "/api/v1/auth/seller-profile/",
        profile_payload(seller_profile_setup["seller"]),
        format="json",
    )
    submitted = client.post("/api/v1/auth/seller-profile/submit-kyc/", {})
    edit_pending = client.patch(
        "/api/v1/auth/seller-profile/",
        {"description": "Changed while pending"},
        format="json",
    )

    assert empty.status_code == 200
    assert empty.data["data"] is None
    assert created.status_code == 200
    assert created.data["data"]["kyc_status"] == SellerProfile.KycStatus.DRAFT
    assert submitted.status_code == 200
    assert submitted.data["data"]["kyc_status"] == SellerProfile.KycStatus.PENDING
    assert edit_pending.status_code == 400


def test_super_admin_reviews_pending_seller_kyc(seller_profile_setup):
    seller_client = APIClient()
    seller_client.force_authenticate(seller_profile_setup["seller"])
    seller_client.patch(
        "/api/v1/auth/seller-profile/",
        profile_payload(seller_profile_setup["seller"]),
        format="json",
    )
    seller_client.post("/api/v1/auth/seller-profile/submit-kyc/", {})
    profile = SellerProfile.objects.get(user=seller_profile_setup["seller"])

    admin_client = APIClient()
    admin_client.force_authenticate(seller_profile_setup["admin"])
    queue = admin_client.get("/api/v1/admin/seller-profiles/?kyc_status=pending")
    approved = admin_client.post(
        f"/api/v1/admin/seller-profiles/{profile.id}/approve/",
        {},
        format="json",
    )
    repeated = admin_client.post(
        f"/api/v1/admin/seller-profiles/{profile.id}/approve/",
        {},
        format="json",
    )

    assert queue.status_code == 200
    assert [row["id"] for row in queue.data["data"]["results"]] == [str(profile.id)]
    assert approved.status_code == 200
    assert approved.data["data"]["kyc_status"] == SellerProfile.KycStatus.APPROVED
    assert (
        approved.data["data"]["reviewed_by_email"]
        == seller_profile_setup["admin"].email
    )
    assert repeated.status_code == 400

    changed = seller_client.patch(
        "/api/v1/auth/seller-profile/",
        {"tax_identifier": "GSTIN-UPDATED-456"},
        format="json",
    )
    assert changed.status_code == 200
    assert changed.data["data"]["kyc_status"] == SellerProfile.KycStatus.DRAFT


def test_non_seller_cannot_create_store_profile(seller_profile_setup):
    client = APIClient()
    client.force_authenticate(seller_profile_setup["outsider"])

    response = client.patch(
        "/api/v1/auth/seller-profile/",
        profile_payload(seller_profile_setup["seller"]),
        format="json",
    )

    assert response.status_code == 403
    assert SellerProfile.objects.count() == 0


def test_kyc_document_must_be_owned_and_scanned(seller_profile_setup):
    client = APIClient()
    client.force_authenticate(seller_profile_setup["seller"])
    payload = profile_payload(seller_profile_setup["outsider"])

    response = client.patch(
        "/api/v1/auth/seller-profile/",
        payload,
        format="json",
    )

    assert response.status_code == 400
    assert SellerProfile.objects.count() == 0
