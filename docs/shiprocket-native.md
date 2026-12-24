# Shiprocket direct API

Select **Shiprocket — direct API (India)** in Admin > Operations > Add a delivery partner (`shiprocket_native`). The older `shiprocket` adapter remains a middleware connector; it is deliberately not silently changed for existing installations.

## Current setup

Enter the API-user email, password and registered pickup name in the masked
carrier fields. Credentials are encrypted on the server; store accounts have
independent values. See [current setup](NATIVE_CARRIERS.md). The environment JSON
instructions below remain an optional advanced compatibility path.

## Configuration

Create an API user in Shiprocket, register the real pickup location and configure a backend environment variable containing JSON:

```json
{"email":"API_USER_EMAIL","password":"API_USER_PASSWORD","pickup_location":"REGISTERED_PICKUP_NAME"}
```

Enter only that variable's name in the admin form. For a seller-specific shipping account, use a separate variable with the existing `SHIPPING_STORE_<SELLER_UUID_WITHOUT_HYPHENS>_` prefix. The registered pickup postcode must equal the selected warehouse postcode. No middleware endpoint is required.

This adapter implements domestic India forward shipments in INR, including COD. Configure complete recipient name/address/phone, positive package weight and dimensions and whole-number item quantities. It does not claim international or reverse-pickup support. The manual adapter continues to represent manual fulfilment, not carrier postage.

## Flow

1. Authenticate the API user; tokens are cached for eight days (below the documented ten-day validity). A 401 invalidates the cached token. Mutation requests are not automatically replayed.
2. Verify registered pickup location and get serviceability/rates. COD-incompatible couriers and invalid prices are rejected. A selected shipping-method service code is treated as a courier ID; otherwise select the cheapest compatible courier.
3. Create an order using the internal shipment UUID as the merchant reference.
4. Save carrier order/shipment IDs before assigning AWB, requesting a label or scheduling pickup. The chosen courier is preserved for AWB assignment.
5. Persist AWB, HTTPS label URL and pickup confirmation. Only then mark the internal shipment label-ready.
6. Retrieve tracking by AWB and cancel by carrier order ID. Only the documented HTTP 204 cancellation acknowledgement marks it cancelled. HTTP 200/202 responses require reconciliation instead of claiming completion.

The existing shipment `provider_snapshot.native_booking` stores progress and non-secret references. If an order-creation request has an unknown outcome, retry first searches by the merchant reference; an ambiguous result stops for reconciliation. It never blindly posts another order. Label/pickup failure retries resume the same booking. Carrier fallback and selecting a different provider are blocked while native booking progress exists. Resume a failed booking through the existing admin provider-reselection action using the same provider. No database migration is required.

## Tracking webhooks

Configure a backend variable containing a random webhook token, then reference it in **Shipping partner keys > Webhook secret variable name**, or the matching seller shipping account.

Configure Shiprocket's webhook URL as:

`https://YOUR_BACKEND/api/v1/shipping/webhooks/YOUR_PROVIDER_CODE/`

Check the shipping URL mount in your deployment if it differs. The provider code and full URL must avoid Shiprocket's reserved words (`shiprocket`, `kartrocket`, `sr`, `kr`); use a neutral code such as `india-parcels`. Set the same token in Shiprocket's webhook security-token field. Shiprocket sends it in `x-api-key`. Unlike the provider's optional-token default, AnimoraX requires authentication. Use HTTPS.

The backend resolves the shipment's own account before checking the token, normalizes native tracking payloads, preserves India timezone for naive carrier timestamps, deduplicates callbacks and applies existing order/delivery-verification rules. Unmapped statuses are logged as ignored rather than invented. Bridge callbacks keep their existing HMAC contract.

## Verification limits

Mocked tests cover endpoints, package mapping, courier selection, interrupted label recovery, unknown booking outcomes, webhook normalization/token checks and cancellation acknowledgement. Credentials and live booking are not tested. Validate account onboarding, real rates, AWB/labels, pickup and webhook delivery before enabling for buyers.

Official contracts: https://apidocs.shiprocket.in/ and https://support.shiprocket.in/support/solutions/articles/43000337456-shiprocket-api-document-helpsheet
