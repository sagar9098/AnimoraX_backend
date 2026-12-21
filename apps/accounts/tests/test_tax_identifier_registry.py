from types import SimpleNamespace
from unittest.mock import patch

from apps.accounts.models import User
from apps.accounts.serializers import UserProfileSerializer
from apps.marketplace.tax_identifiers import TaxIdentifierDefinitionSerializer


def test_dynamic_profile_validation_uses_admin_registry():
    definition = {
        "code": "tin",
        "name": "Taxpayer ID",
        "country": "US",
        "validation": "numeric",
        "min_length": 9,
        "max_length": 9,
    }
    checked = TaxIdentifierDefinitionSerializer(data=definition)
    assert checked.is_valid(), checked.errors
    config = SimpleNamespace(
        customer_tax_identifier_definitions=[checked.validated_data],
        customer_tax_identifier_types=["tin"],
    )
    fields = {
        "billing_company_name": "Example",
        "billing_tax_country": "US",
        "billing_tax_type": "tin",
        "billing_tax_number": "123456789",
    }
    with patch("apps.marketplace.policies.business_settings", return_value=config):
        form = UserProfileSerializer(User(), data=fields, partial=True)
        assert form.is_valid(), form.errors
        for invalid_number in ("123", "ABCDEFGHI"):
            form = UserProfileSerializer(
                User(),
                data={**fields, "billing_tax_number": invalid_number},
                partial=True,
            )
            assert not form.is_valid()
            assert "billing_tax_number" in form.errors
        config.customer_tax_identifier_types = []
        form = UserProfileSerializer(User(), data=fields, partial=True)
        assert not form.is_valid()
        assert "billing_tax_type" in form.errors


def test_custom_definitions_cannot_weaken_standard_validation():
    form = TaxIdentifierDefinitionSerializer(
        data={
            "code": "gstin",
            "name": "GSTIN",
            "validation": "alphanumeric",
        }
    )
    assert not form.is_valid()


def test_invalid_length_bounds_are_rejected():
    form = TaxIdentifierDefinitionSerializer(
        data={
            "code": "tin",
            "name": "Taxpayer ID",
            "validation": "numeric",
            "min_length": 12,
            "max_length": 9,
        }
    )
    assert not form.is_valid()
