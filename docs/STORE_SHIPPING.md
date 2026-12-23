# Store shipping

Each marketplace seller is a store. Django owns carrier credentials and shipping
configuration. Next.js receives prices, methods, shipment history and authorized
label links, never carrier token values or credential environment references in
API responses.

## Configure a store

1. Register the carrier or HTTP bridge in `/admin/operations`.
2. Open `/admin/shipping` and enter the seller ID, or use `/seller/shipping` as
   that seller. Add an account for each carrier. Configure the actual secret on
   the Django server and enter only its variable name in the form.
3. Credential references must start with
   `SHIPPING_STORE_<SELLER_UUID_WITHOUT_HYPHENS_IN_UPPERCASE>_`.
   Use separate suffixes for different carriers and webhook secrets. References
   cannot cross stores. Account owner and carrier are immutable after creation.
4. Add zones using two-letter country codes and optional exact postal codes.
5. Add live, flat-rate or free methods linked to a zone and carrier. Minimum
   merchandise value is evaluated after discounts, before tax. A carrier service
   code is passed to the bridge for rate calculation and shipment creation.
6. For flat methods, add weight bands with a base charge and optional per-kg
   charge. Matching bands use the largest minimum weight first. Set per-kg to
   zero for a fixed charge. Free methods require no weight-band row.

Once any methods exist for a store, only matching active zones and methods are
offered. Disabling every method stops shipping for that store. Stores without
methods retain the existing global carrier-selection behavior. Once a carrier
has store accounts, stores without their own active account cannot borrow that
carrier's global credentials. Inactive accounts cannot fall back to global keys.

The buyer sees carrier/method prices and delivery estimates per seller at
checkout. Changing an option creates a new server-priced checkout quote. The
buyer never submits an authoritative amount. Currency mismatches are rejected;
there is no implicit currency conversion. Free and flat methods still check
carrier serviceability: subsidizing shipping does not make a carrier available
where it cannot deliver.

## Packages and international orders

Edit **Package and customs** on existing variants in `/seller/products` to set
weight in kg, dimensions in cm, a 6–12 digit HS tariff code, and a two-letter
country of manufacture. International checkout requires all those values.

The current packing model is one consolidated package per seller order: weight
is summed, length and width use the largest item, and height is stacked by item
quantity. Shipment items preserve allocations and item snapshots. The outbound
request includes the full shipper/delivery address, contact information,
package measurements and customs items with declared currency and DAP terms.
The carrier service code is frozen on the quote. Tracking remains stored in
`ShipmentTrackingEvent`; no duplicate tracking-event table was introduced.

## Labels, returns and webhooks

`ShippingLabel` stores private PDF bytes or a carrier HTTPS label URL. The HTTP
bridge may return `label_base64` for a PDF (maximum encoded size 14 MB), or
`label_url`. Downloads require an owning seller, owning customer or Admin.
Responses disable caching, including through the Next.js proxy. Manual carrier
labels are real printable PDFs clearly marked as manual fulfilment, not paid
carrier postage.

Reverse pickup creates an authorized return-label record and the buyer/seller
return pages offer the download. Requests reverse the origin/destination and
include package/customs data. Store-scoped webhook secrets verify the shipment's
own account; event IDs are deduplicated within that account. Signed tracking
events and explicit tracking refreshes update shipment and order states. There
is no periodic carrier polling scheduler; configure middleware webhooks for
automatic updates.

## Upgrade

Back up the database, run `python manage.py migrate`, then run
`python manage.py backfill_shipping_records`. The backfill creates allocations,
package snapshots and manual PDF labels for historical shipments/returns,
without making carrier bookings. It is idempotent. Restart the Django process.

New models: `ShippingAccount`, `ShippingZone`, `ShippingMethod`, `ShippingRate`,
`ShipmentItem`, `ShippingLabel`. Existing `ShippingProvider`, `Shipment`,
`ShipmentTrackingEvent` and `ShippingWebhookEvent` remain in use.

The named carriers and aggregators still use the documented
[HTTP bridge contract](DHL_EXPRESS.md). This work does not turn those connectors
into native provider SDK integrations. Live rates, purchased postage and carrier
tracking require approved carrier accounts, credentials and working middleware.

## Current native registry (22 December 2026)

Earlier middleware-only descriptions apply to the legacy adapter keys, not the newer native adapters. `apps/shipping/providers/registry.py` registers `shiprocket_native`, `dhl_express_native`, `australia_post_native`, `easyship_native`, `shippo_native` and `easypost_native`. Their source modules define credentials, account constraints and supported operations. Legacy keys such as `dtdc` and `xpressbees` continue to use a configured HTTP bridge; AfterShip tracking is not direct carrier booking. Native adapter availability does not certify a live account or every operation. See the current buyer shipping guide for selection and acceptance steps.
