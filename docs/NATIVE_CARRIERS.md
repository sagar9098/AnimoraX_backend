# Direct carrier setup - 24 December 2026

## Admin setup

1. Open **Admin > Operations > Add a delivery partner**. Choose the direct API integration. New setup no longer presents named HTTP bridges as carrier APIs.
2. Enter the credentials issued by that carrier in its individual masked fields. Save a separate provider code for each account/environment. Shiprocket webhook users should use a neutral code such as `india-parcels`, avoiding the reserved words described in Shiprocket's webhook documentation.
3. Complete **Carrier settings**. Test/staging credentials belong to the matching carrier environment. Selecting test mode does not turn a live credential into a test account.
4. Save. For later changes, open **Shipping partner keys**, select the partner, update the relevant fields/settings and save. Blank credential fields preserve existing values. The server never returns saved secret values.
5. Choose **Test saved connection**. This checks authentication/read access without buying a label. Successful authentication does not prove approval for every service, contract, route or label purchase.
6. Configure warehouse contacts, package weight/dimensions, service areas and selection rules. Add store zones/methods in **Store shipping settings**. Use a carrier service code where required. Rates retain their actual currency; they are not merely relabelled.
7. Run a carrier-approved sandbox shipment, tracking refresh and cancellation/refund acceptance check before processing real orders. A production label can incur a real charge.

## Credentials and supported scope

| Integration | Credentials entered in the form | Required settings and scope | Official reference |
| --- | --- | --- | --- |
| DHL Express MyDHL REST 3.4.1 | API username/key, API password/secret, account number | Optional product code and test environment. Rates, labels, tracking; COD/reverse unavailable, voids require carrier support. | [MyDHL](https://developer.dhl.com/api-reference/dhl-express-mydhl-api) |
| Shiprocket external v1 | Dedicated API-user email/password and exact registered pickup name | API user is created in Settings > API; warehouse postcode must match the registered pickup location. India/INR forward and COD, AWB, label, pickup and tracking. | [Shiprocket](https://apidocs.shiprocket.in/) |
| Australia Post shipping v1 | API key, API password, 10-digit eParcel account number | Contract product ID; matching test account where applicable. Domestic AUD, one parcel. Account manifest is submitted. Not StarTrack; no COD/reverse, voids require support. | [Australia Post](https://developers.auspost.com.au/content/apis/shipping-and-tracking/reference-restful.html) |
| Easyship 2024-09 | API access token | Shipment/rate/label scopes and complete contacts/customs data. Rates, labels, authenticated tracking polling. No COD/reverse. | [Easyship authentication](https://developers.easyship.com/reference/authentication) |
| Shippo | API token | Live/test token selects its environment. Rates, label purchases, tracking and postage-refund requests. Return services must be explicitly configured. No COD. | [Shippo API](https://docs.goshippo.com/api-reference/overview) |
| EasyPost | API key | Live/test key selects its environment. Rates, label purchases, tracking and postage-refund requests. Return services must be explicitly configured. No COD. | [EasyPost authentication](https://docs.easypost.com/docs/authentication) |
| Delhivery B2C | API token, case-sensitive registered client name and pickup location | India/INR, one forward parcel. S/E billing mode, matching staging/live token. PIN serviceability, estimated charges, form-encoded manifestation, PDF label, tracking and cancellation. Confirm that pickup is arranged in Delhivery One or via account auto-pickup. No reverse/QC. | [Delhivery integration steps](https://one.delhivery.com/developer-portal/document/b2c/detail/integration-steps) |
| Sendcloud v3 | Public and private API keys | Shipping option code; optional contract ID. Domestic prepaid, one parcel. Quotes, synchronous announcement, authenticated label download, tracking, cancellation confirmation. Arrange pickup/drop-off with your contract. There is no separate sandbox host. | [Sendcloud v3 announcement](https://sendcloud.dev/api/v3/shipments/create-and-announce-a-shipment-synchronously) |
| Royal Mail Click & Drop | Authorisation key | OBA account confirmation, tracked service code and shipping account name when multiple. Domestic GBP, one parcel. Configure a flat/free store method: Click & Drop does not supply live carrier rates. Label creation/download and pre-manifest order deletion use the direct API. Manifest daily in Click & Drop. Delivery scans require the separate Royal Mail tracking service/portal; despatched is never treated as delivered. OLP label purchase is not supported. | [Official Click & Drop API](https://api.parcel.royalmail.com/) |
| Canada Post contract REST | API username/password, customer number and contract ID | Service code, matching development/live account, two-letter province codes. Domestic CAD, one parcel. Rating v4, shipping v8 (transmitted to the account) and tracking v2. Arrange contract pickup/drop-off. Transmitted labels require a carrier-approved refund; a DELETE/void is not a refund. | [Create shipment](https://www.canadapost-postescanada.ca/info/mc/business/productsservices/developers/services/shippingmanifest/createshipment.jsf), [rating](https://www.canadapost-postescanada.ca/info/mc/business/productsservices/developers/services/rating/getrates/default.jsf) |
| USPS | OAuth Client ID/Secret, CRID, MID and active EPS account number | USPS Ship Labels/API approval, appropriate COMMERCIAL/CONTRACT price type, mail class/rate indicator/processing category. Domestic USD prepaid, one parcel; two-letter state codes. OAuth, payment authorisation, rate search, labels v3, reprint reconciliation, tracking v3r2 and confirmed label cancellation. Military/territory/customs routes excluded. DISPUTED refund requests are not marked cancelled. | [Getting started](https://developers.usps.com/getting-started), [Labels](https://developers.usps.com/domesticlabelsv3), [Payments](https://developers.usps.com/paymentsv3) |

DTDC and XpressBees are not offered as new direct integrations without their merchant API specifications. An AfterShip tracking page is not evidence of a direct booking contract. Existing legacy adapter keys remain compatible with their configured middleware; they are explicitly identified as legacy connections. Their existing secrets/payloads are not silently reused as native credentials.

## Store accounts

Each seller can configure an independent account in `/seller/shipping`; Admin can select the seller in `/admin/shipping`. The same carrier-specific credential form is used. Store account owner and carrier cannot be changed after creation. A store account never borrows missing platform credentials. An inactive account cannot fall back to the platform account.

Provider settings define the environment and service defaults. Use a separate provider for a different environment/contract configuration. A store method can select its own supported service code. Disable providers/accounts/methods when they should no longer be used.

## Secrets and deployment

Run `python manage.py migrate shipping` and restart the backend before deploying the new UI. Migration `0011_encrypted_carrier_credentials` adds encrypted provider/store credential columns without clearing existing configuration or accounts. No new mandatory environment variable is introduced.

Credentials are encrypted with a key derived from the existing Django `SECRET_KEY`. Keep the original key with your deployment secrets when moving/restoring the database. Database backup alone does not make encrypted values portable to a different key. A decryption failure is reported rather than falling back to unrelated credentials.

Environment references remain an optional advanced compatibility path. Native grouped credentials use the documented JSON fields; token-based providers use the raw token. Store references retain the `SHIPPING_STORE_<UPPERCASE_SELLER_UUID_WITHOUT_HYPHENS>_` namespace. Do not put secrets in carrier settings JSON or endpoint URLs.

## Tracking, retries and refunds

The existing tracking-refresh action calls the native carrier directly. Polling-only adapters reject unauthenticated webhook ingestion. Shiprocket, Shippo and EasyPost retain their carrier-specific authenticated webhook verification. This change does not introduce a periodic tracking worker: deploy an appropriate schedule separately if automatic refresh is required.

Native progress is saved in the shipment booking journal. Delhivery reconciles by merchant reference, Sendcloud uses `external_reference_id`, Canada Post uses `customer-request-id`, Click & Drop reconciles by order reference, and USPS retries use reprint with the original idempotency key. An uncertain booking never blindly buys another label. Pending cancellation or refund requests do not become completed financial/delivery events.

## Verification limits

Local transport/serializer/ownership tests use synthetic credentials and mocked carrier responses. Request formats were checked against official OpenAPI definitions and Canada Post XSDs. No live credential acceptance, chargeable label purchase, real pickup, postage refund or physical delivery was performed.

Verification on 24 December 2026: 183 shipping/return regression tests passed; the final native transport/journal unit subset also passed (28 tests). The existing frontend suite passed 222 tests, four new shipping form tests passed, and the production build completed. Python lint, TypeScript, targeted frontend lint and Django system/migration checks passed.
