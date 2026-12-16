def billing_address_snapshot(address, user):
    """Freeze the buyer's declared billing identity when a checkout quote is made."""
    snapshot = address.snapshot()
    if not user.billing_company_name and not user.billing_tax_number:
        return snapshot
    snapshot.update(
        {
            "company_name": user.billing_company_name,
            "tax_country_code": user.billing_tax_country,
            "tax_identifier_type": user.billing_tax_type,
            "tax_identifier": user.billing_tax_number,
            "gstin": user.billing_tax_number
            if user.billing_tax_type == "gstin"
            else "",
        }
    )
    return snapshot
