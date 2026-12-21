# DHL Express native adapter

Adapter key: `dhl_express_native`. Contract reviewed against the supplied official `dpdhl-express-api-3.4.1.yaml`, version 3.4.1. The source YAML remains unchanged in the user's Downloads directory.

Set the selected credential environment variable on the backend to a JSON object:

```json
{"username":"YOUR_API_USERNAME","password":"YOUR_API_PASSWORD","account_number":"YOUR_DHL_ACCOUNT"}
```

Carrier configuration accepts `sandbox: true` for the official test environment, an optional `product_code`, and `request_pickup: true`. Production uses `https://express.api.dhl.com/mydhlapi`; test uses its `/test` environment. Neither mode uses the mock server. Secrets must not be entered in configuration JSON.

Implemented operations:

- Native account authentication and reference-data health check.
- Account rates with metric packages; only finite, nonnegative BILLC prices in the order's currency are eligible.
- Domestic and international shipment creation and carrier PDF label output. International declarations use the order's items, prices, HS codes, manufacturing countries, weights and seller order reference/date. Missing customs information fails before shipment creation. Country-specific extra regulatory requirements may still require merchant onboarding/configuration.
- Optional pickup requested as part of shipment creation.
- Authenticated tracking polling using matching AWB, carrier event dates and explicit GMT offsets.

Important limits:

- REST 3.4.1 has a pickup cancellation operation, but does not expose a shipment/postage void operation. A shipment cancellation request returns `shipment_void_requires_dhl_support`; it does not falsely report cancellation after cancelling only the pickup.
- COD and reverse pickup are not enabled by this adapter.
- Tracking uses polling. This adapter does not accept generic bridge webhooks as native DHL events.
- An uncertain shipment POST is never automatically repeated. Its booking journal pins the provider and requires reconciliation with DHL. `Message-Reference` is not treated as a documented idempotency key.
- Merchant credentials, actual rate agreements, pickup eligibility, labels and country-specific customs acceptance still require sandbox/live acceptance tests. Mocked tests are not carrier certification.
