from types import SimpleNamespace
from unittest.mock import patch

from apps.accounts.billing_profile import billing_address_snapshot
from apps.billing.pdf import buyer_tax_line


def test_custom_tax_name_and_number_are_frozen_at_checkout():
    definition = {"code": "tin", "name": "Taxpayer ID"}
    config = SimpleNamespace(customer_tax_identifier_definitions=[definition])
    user = SimpleNamespace(
        billing_company_name="Example Business",
        billing_tax_country="US",
        billing_tax_type="tin",
        billing_tax_number="123456789",
    )
    with patch("apps.marketplace.policies.business_settings", return_value=config):
        snapshot = billing_address_snapshot(SimpleNamespace(snapshot=lambda: {}), user)
    definition["name"] = "Changed name"
    user.billing_tax_number = "987654321"
    assert snapshot["company_name"] == "Example Business"
    assert buyer_tax_line(snapshot) == "Taxpayer ID: 123456789"


def test_legacy_invoice_identity_and_no_number_remain_supported():
    assert buyer_tax_line({"gstin": "08ABCDE1234F1Z5"}) == "GSTIN: 08ABCDE1234F1Z5"
    assert (
        buyer_tax_line({"tax_identifier_type": "vat", "tax_identifier": "GB123456789"})
        == "VAT: GB123456789"
    )
    assert buyer_tax_line({"name": "Customer"}) == ""
