# DHL Express delivery connector

For store accounts, zones, comparison and private PDF label support, see
[Store shipping](STORE_SHIPPING.md). The bridge may now return `label_base64`
for a PDF, as well as an HTTPS `label_url`; both produce authorized label records.

The `dhl_express` adapter uses the same configurable HTTP bridge contract as
the other named carriers. It is **not a native MyDHL REST adapter**. A DHL-aware
middleware service must translate these requests into MyDHL API calls and map
the responses back. Do not enter direct MyDHL URLs in these fields.

In `/admin/operations`, a Super Admin can select **DHL Express (HTTP bridge)**,
enter the five HTTPS endpoints and a server environment-variable name holding
the bridge bearer token (suggested: `DHL_EXPRESS_BRIDGE_TOKEN`). Never enter the
token itself in the admin form. The existing provider connection test and
selection rules apply. No provider is automatically activated or made default.

All endpoints receive JSON POST requests with `Authorization: Bearer <token>`:

- Health: `{}`; return `{ "healthy": true }` only after checking upstream access.
- Rate: `origin_postal_code`, `destination`, `weight`, `length`, `width`,
  `height`, `declared_value`, `cod`, `reverse`. Return `serviceable`, `rate`,
  `currency`, `estimated_days`, `supports_cod`. Rates must use the checkout
  currency; do not silently reinterpret another currency as INR.
- Create: `idempotency_key`, `seller_order_number`, `origin`, `destination`,
  `items`, `declared_value`, `cod`, `reverse`. Return `shipment_id`,
  `tracking_number`, optionally an HTTPS `label_url`, `label_format`, and
  ISO-8601 `estimated_delivery_at`. Enforce idempotency in the middleware to
  avoid duplicate DHL bookings on retries. Persist labels securely and return
  an HTTPS URL, or return a PDF in `label_base64` for private application storage.
- Cancel: `shipment_id`, `tracking_number`; return `status` only after the
  requested cancellation actually succeeds. A pickup cancellation must not
  be treated as cancellation of an already dispatched shipment.
- Track: `shipment_id`, `tracking_number`; return normalized `status`,
  ISO-8601 `occurred_at`, `event_id`, `location`, `description`.

COD and reverse pickup are disabled when creating a bridge provider from the
frontend. Enable capabilities through the backend admin only after confirming
account and middleware support. Configure service areas before routing orders.

MyDHL credentials and account details belong in the middleware's secure server
configuration. Live DHL booking, label generation and tracking require that
middleware and an approved DHL account; they have not been verified locally.
