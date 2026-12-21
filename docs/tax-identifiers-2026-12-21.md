# Billing tax identifiers — 2026-12-21

Admin → Payments & rewards → Tax definitions → Billing tax identifier types.
Add or edit a code, display name, country, number format and length limits.
Enable the type and save. Disabling retains existing profile and order data.
This registry controls billing identifiers; sales tax rates remain separate.

Consumers: website account tax details, seller website profile, customer app tax
details, seller app account profile and Store settings identifier checkboxes.
All consume `marketplace/config/` definitions and enabled codes. Profile PATCH
validates the selected code, country, number format and length on the backend.

Deployment requires `python manage.py migrate` on the backend before deploying
the updated web/app clients. Migrations add the default GSTIN/VAT registry and
remove the fixed choice constraint from the existing billing type field. They
do not delete accounts, profiles, orders or stored tax numbers.

New files:
- backend/apps/marketplace/tax_identifiers.py
- backend/apps/marketplace/migrations/0049_businesssettings_customer_tax_identifier_definitions.py
- backend/apps/accounts/migrations/0017_alter_user_billing_tax_type.py
- backend/apps/accounts/tests/test_tax_identifier_registry.py
- frontend/components/marketplace/TaxIdentifierSettings.tsx
- frontend/components/account/BillingTaxForm.tsx
- docs/tax-identifiers-2026-12-21.md

Validation: frontend TypeScript passed; seller analyzer passed; customer profile
analyzer passed; backend system check, migration consistency and scoped Ruff
checks passed; 3 isolated registry validation tests passed. The DB-backed billing
suite stalled during database setup and was stopped; it is not marked passed.
Production migrations, deployment and push were not performed.

Invoice follow-up: checkout now freezes the administrator's tax-type display
name alongside the buyer company, country and number. Invoice issuance copies
that label into its immutable data; the PDF prints the saved label and number.
Legacy invoices with only a GSTIN remain supported. Later profile/registry
changes do not update previously issued invoices. This is billing identity,
not an automatic tax exemption, credit approval or government registration check.
Five isolated registry/invoice identity tests passed. Profile analyzer and web
TypeScript checks passed. No production records were rewritten.

Source references:
- https://cbic-gst.gov.in/gst-invoice-rules.html
- https://upload.indiacode.nic.in/showfile?actid=AC_CEN_2_2_00042_201712_1517807328102&filename=a2017-12.pdf&type=actfile

Additional new test: backend/apps/billing/tests/test_tax_identity_snapshot.py.

Push verification: production frontend build and five targeted web tests passed.
Duplicate Store settings controls were removed; Tax definitions owns these settings.
