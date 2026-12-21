from datetime import UTC
from types import SimpleNamespace
from unittest.mock import patch

from apps.accounts.billing_profile import billing_address_snapshot
from apps.billing.pdf import buyer_tax_line


def test_supplier_identifier_is_saved_without_mislabeling_non_gst_registrations():
    from apps.billing.services import _supplier

    profile = SimpleNamespace(
        store_name="Seller",
        legal_name="Seller Business",
        support_email="",
        tax_identifier="08ABCDE1234F1Z5",
    )
    order = SimpleNamespace(
        seller=SimpleNamespace(seller_profile=profile), warehouse=None
    )
    supplier = _supplier(order)
    profile.tax_identifier = "US123456789"
    assert buyer_tax_line(supplier) == "GSTIN: 08ABCDE1234F1Z5"
    assert buyer_tax_line(_supplier(order)) == "Tax ID: US123456789"


def test_generated_pdf_contains_both_supplier_and_buyer_tax_numbers():
    from datetime import datetime

    from apps.billing import pdf as module
    from apps.billing.models import Invoice

    data = {
        "supplier": {
            "store_name": "Seller Store",
            "legal_name": "Seller Business",
            "gstin": "08ABCDE1234F1Z5",
            "address": {},
        },
        "buyer": {
            "name": "Buyer Business",
            "tax_identifier": "123456789",
            "tax_identifier_type": "tin",
            "tax_identifier_label": "Taxpayer ID",
            "address": {},
        },
        "totals": {
            key: "0"
            for key in [
                "taxable",
                "cgst",
                "sgst",
                "igst",
                "tax",
                "shipping",
                "grand_total",
            ]
        },
        "order_number": "ORDER-1",
        "package_number": "PACKAGE-1",
        "order_date": "2026-12-21T12:00:00+00:00",
        "payment_method": "cod",
        "currency": "INR",
        "amount_in_words": "Zero rupees",
        "lines": [],
    }
    invoice = SimpleNamespace(
        data=data,
        number="INV-1",
        supply_type=Invoice.SupplyType.INTRA_STATE,
        status=Invoice.Status.ISSUED,
        issued_at=datetime(2026, 12, 21, tzinfo=UTC),
    )
    original = module.InvoicePDF

    def uncompressed(value):
        document = original(value)
        document.set_compression(False)
        return document

    with (
        patch.object(module, "InvoicePDF", side_effect=uncompressed),
        patch.object(original, "image"),
        patch.object(module, "get_branding", return_value=None),
        patch.object(module, "brand_name", return_value="Marketplace"),
        patch.object(module, "logo_bytes", return_value=b""),
    ):
        output = module.render_invoice_pdf(invoice)
    assert output.startswith(b"%PDF")
    assert b"Seller Business" in output
    assert b"GSTIN: 08ABCDE1234F1Z5" in output
    assert b"Buyer Business" in output
    assert b"Taxpayer ID: 123456789" in output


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
