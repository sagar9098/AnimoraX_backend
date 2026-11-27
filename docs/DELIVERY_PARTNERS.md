# Delivery partner HTTP bridges

Store-specific accounts, delivery zones, pricing methods and private labels are
configured through the [Store shipping workflow](STORE_SHIPPING.md).

The following delivery partners are available in the backend registry and the
Super Admin delivery partner form at `/admin/operations`:

| Partner | Adapter code | Suggested bridge token variable |
| --- | --- | --- |
| DHL Express | `dhl_express` | `DHL_EXPRESS_BRIDGE_TOKEN` |
| Australia Post | `australia_post` | `AUSTRALIA_POST_BRIDGE_TOKEN` |
| Canada Post | `canada_post` | `CANADA_POST_BRIDGE_TOKEN` |
| USPS | `usps` | `USPS_BRIDGE_TOKEN` |
| Royal Mail | `royal_mail` | `ROYAL_MAIL_BRIDGE_TOKEN` |
| Easyship | `easyship` | `EASYSHIP_BRIDGE_TOKEN` |
| Shippo | `shippo` | `SHIPPO_BRIDGE_TOKEN` |
| EasyPost | `easypost` | `EASYPOST_BRIDGE_TOKEN` |
| Sendcloud | `sendcloud` | `SENDCLOUD_BRIDGE_TOKEN` |

These are configurable HTTP bridge connectors, not native integrations with
the named carrier or aggregator APIs. Supply middleware that translates the
AnimoraX shipping contract into the provider API. Entering direct carrier API
URLs will not work. The endpoint payload and response contract is documented
in [the DHL connector guide](DHL_EXPRESS.md) and applies to all these bridges.

Select the partner to prefill its name, code and credential variable name.
Enter the five HTTPS endpoints for rate, shipment creation, cancellation,
tracking and health. Store the bearer token in the backend environment using
the suggested variable, or supply a different variable name. Never paste a
secret into configuration. Save, test the connection, then configure service
areas and selection rules. Confirm upstream access in the bridge health check.

No accounts or active providers are created automatically. Existing defaults
remain in effect. COD and reverse pickup start disabled and should be enabled
only after verifying account and bridge capabilities. The current checkout
uses INR: bridges must return a compatible rate currency and must not relabel
a foreign-currency amount. Live bookings require provider credentials and
working middleware and have not been verified by the mocked adapter tests.
