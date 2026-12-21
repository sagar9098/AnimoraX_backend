from types import SimpleNamespace

import pytest

from apps.accounts.billing_profile import billing_address_snapshot
from apps.accounts.models import User
from apps.accounts.serializers import UserProfileSerializer

pytestmark = pytest.mark.django_db


def test_profile_accepts_and_normalizes_billing_details():
    form = UserProfileSerializer(
        User(),
        data={
            "billing_company_name": " Example Business ",
            "billing_tax_country": "in",
            "billing_tax_type": "gstin",
            "billing_tax_number": "08abcde1234f1z5",
        },
        partial=True,
    )
    assert form.is_valid(), form.errors
    assert form.validated_data["billing_tax_number"] == "08ABCDE1234F1Z5"
    assert form.validated_data["billing_company_name"] == "Example Business"


def test_profile_rejects_tax_number_without_business_name():
    form = UserProfileSerializer(
        User(),
        data={"billing_tax_type": "gstin", "billing_tax_number": "08ABCDE1234F1Z5"},
        partial=True,
    )
    assert not form.is_valid()
    assert "billing_company_name" in form.errors


def test_gstin_format_and_country_are_checked():
    form = UserProfileSerializer(
        User(),
        data={
            "billing_company_name": "Test",
            "billing_tax_country": "GB",
            "billing_tax_type": "gstin",
            "billing_tax_number": "invalid",
        },
        partial=True,
    )
    assert not form.is_valid()
    assert "billing_tax_number" in form.errors


def test_arbitrary_tax_identifier_type_is_rejected():
    form = UserProfileSerializer(
        User(),
        data={
            "billing_company_name": "Test",
            "billing_tax_country": "IN",
            "billing_tax_type": "xyz_tax",
            "billing_tax_number": "anything",
        },
        partial=True,
    )
    assert not form.is_valid()
    assert "billing_tax_type" in form.errors


def test_vat_requires_country_prefix_and_valid_shape():
    form = UserProfileSerializer(
        User(),
        data={
            "billing_company_name": "Test",
            "billing_tax_country": "GB",
            "billing_tax_type": "vat",
            "billing_tax_number": "XYZ123456",
        },
        partial=True,
    )
    assert not form.is_valid()
    assert "billing_tax_number" in form.errors


def test_partial_patch_cannot_clear_legal_name_while_tax_number_remains():
    user = User(
        billing_company_name="Test",
        billing_tax_type="gstin",
        billing_tax_number="08ABCDE1234F1Z5",
    )
    form = UserProfileSerializer(user, data={"billing_company_name": ""}, partial=True)
    assert not form.is_valid()


def test_empty_tax_details_keep_existing_address_shape():
    address = SimpleNamespace(snapshot=lambda: {"recipient_name": "Customer"})
    assert billing_address_snapshot(address, User()) == {"recipient_name": "Customer"}


def test_billing_snapshot_is_independent_of_later_profile_changes():
    user = User(
        billing_company_name="Original Business",
        billing_tax_type="gstin",
        billing_tax_number="08ABCDE1234F1Z5",
    )
    address = SimpleNamespace(snapshot=lambda: {"recipient_name": "Customer"})
    snapshot = billing_address_snapshot(address, user)
    user.billing_company_name = "Changed Business"
    assert snapshot["company_name"] == "Original Business"
    assert snapshot["gstin"] == "08ABCDE1234F1Z5"


def test_admin_defined_numeric_identifier_is_validated_and_preserved():
    from apps.marketplace.models import BusinessSettings
    from apps.marketplace.serializers import BusinessSettingsSerializer

    settings = BusinessSettings.objects.create()
    definition = {
        "code": "tin",
        "name": "Taxpayer ID",
        "validation": "numeric",
        "country": "US",
        "min_length": 9,
        "max_length": 9,
    }
    config = BusinessSettingsSerializer(
        settings,
        data={
            "customer_tax_identifier_definitions": [
                *settings.customer_tax_identifier_definitions,
                definition,
            ],
            "customer_tax_identifier_types": ["tin"],
        },
        partial=True,
    )
    assert config.is_valid(), config.errors
    config.save()
    fields = {
        "billing_company_name": "Example",
        "billing_tax_country": "US",
        "billing_tax_type": "tin",
        "billing_tax_number": "123456789",
    }
    form = UserProfileSerializer(User(), data=fields, partial=True)
    assert form.is_valid(), form.errors
    for number in ("123", "ABCDEFGHI"):
        invalid = UserProfileSerializer(
            User(), data={**fields, "billing_tax_number": number}, partial=True
        )
        assert not invalid.is_valid()
        assert "billing_tax_number" in invalid.errors
    snapshot = billing_address_snapshot(
        SimpleNamespace(snapshot=lambda: {}), User(**fields)
    )
    assert snapshot["tax_identifier_type"] == "tin"
    assert snapshot["tax_identifier"] == "123456789"
    settings.customer_tax_identifier_types = []
    settings.save()
    disabled = UserProfileSerializer(User(), data=fields, partial=True)
    assert not disabled.is_valid()
    assert "billing_tax_type" in disabled.errors


def test_tax_settings_reject_unknown_enabled_types_and_duplicate_codes():
    from apps.marketplace.models import BusinessSettings
    from apps.marketplace.serializers import BusinessSettingsSerializer

    settings = BusinessSettings()
    form = BusinessSettingsSerializer(
        settings, data={"customer_tax_identifier_types": ["unknown"]}, partial=True
    )
    assert not form.is_valid()
    duplicate = settings.customer_tax_identifier_definitions[0]
    form = BusinessSettingsSerializer(
        settings,
        data={"customer_tax_identifier_definitions": [duplicate, duplicate]},
        partial=True,
    )
    assert not form.is_valid()
