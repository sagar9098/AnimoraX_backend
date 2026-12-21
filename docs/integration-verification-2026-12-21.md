# Integration verification - 2026-12-21

Source review and mocked adapter verification; no live payment, refund, courier booking, email or campaign was sent. Production configuration and credentials were not inspected or changed. This is not a live-provider certification.

## Read-only reference

The local 6valley 16.5 new-install ZIP was inspected without extraction or modification. Relevant paths inside it:

- `Modules/Courier/CourierProviders/ShiprocketProvider.php`
- `Modules/Courier/CourierProviders/DelhiveryProvider.php`
- `app/Http/Controllers/Payment_Methods/PaymobController.php`
- `app/Http/Controllers/Payment_Methods/SenangPayController.php`

6valley has carrier-specific adapters. Its Paymob implementation uses a different checkout generation from AnimoraX's intention/unified checkout. Matching a reference implementation byte-for-byte is not a compatibility requirement.

## Confirmed fixes

- Added `shiprocket_native` as a separate direct domestic-forward adapter: authentication, pickup validation, rate/courier selection, order/AWB/label/pickup, tracking, strict cancellation acknowledgement and authenticated native webhooks. Booking progress prevents blind recreation and cross-carrier fallback after an uncertain external side effect. Existing bridge installations are preserved. See `shiprocket-native.md`.
- Added native EasyPost v2, Shippo (2018-02-08), Easyship (2024-09) and DHL Express (3.4.1) adapters with administrator options. See their individual guides for exact capabilities and limits.
- Paymob: added the documented refund request with Token authorization, transaction ID and minor-unit amount. Reject failed, mismatched-parent, mismatched-amount and mismatched-currency responses. Pending responses stay pending; completed refund callbacks normalize into the existing refund reconciliation path.
- Generic notification bridge: require a nonempty provider message ID and reject explicit error/failed acknowledgement instead of generating a synthetic success reference.
- Shipping bridge: reject non-object/error responses, non-boolean serviceability, negative/nonfinite prices and absent shipment references. Cancellation now requires an explicit cancellation status; tracking requires an explicit status. Numeric shipment references remain supported.

## Provider status

| Area | Current status | Outstanding verification |
| --- | --- | --- |
| Razorpay | Native order/verification/refund code; documented refund endpoint matches | Sandbox end-to-end and account configuration |
| Stripe | Native Checkout Session/refund code; documented checkout endpoint matches | Sandbox end-to-end and account configuration |
| PayPal | Native Orders v2/capture/refund code; endpoint families match | Sandbox end-to-end and account configuration |
| PhonePe | Native v2 checkout/refund code | Full official SDK parity and sandbox end-to-end |
| Paystack | Native initialization/verification/refund code; documented refund route and amount units match | Sandbox end-to-end |
| Flutterwave | Native payment/verification/refund code; documented v3 refund route matches | Sandbox end-to-end |
| Mercado Pago | Native preference/payment/refund code | Official reference was inaccessible through browser; not certified |
| bKash | Native tokenized checkout/refund code | Full official contract and merchant sandbox verification pending |
| SSLCommerz | Native session/validation/refund code; documented refund route/method match | Merchant sandbox and refund reconciliation verification |
| LiqPay | Native checkout/status/refund code; documented server-to-server endpoint family matches | Merchant sandbox and pending-refund reconciliation verification |
| PayTabs | Native hosted checkout/query/refund code; documented refund request shape matches | Merchant sandbox verification |
| Paytm | Native checkout/status/refund code | Full current endpoint contract and merchant sandbox verification pending |
| Paymob | Native unified checkout; refund and callback gap fixed | Merchant sandbox verification, including asynchronous refunds |
| SenangPay | Hosted payment/callback flow; API refund intentionally unsupported | Current merchant refund process and sandbox verification |
| Manual payment | Local/manual workflow | Does not move money through a third party |
| Shiprocket direct (`shiprocket_native`) | New native domestic India forward adapter, COD supported | Real credentials, booking/label/pickup/webhook acceptance; international/reverse unsupported |
| EasyPost direct (`easypost_native`) | Native rates, postage/label purchase, tracking, refunds and allowlisted return labels | Merchant acceptance and native webhook configuration |
| Shippo direct (`shippo_native`) | Native rates, postage/label purchase, tracking, refunds and allowlisted return labels | Merchant acceptance and account-enabled HMAC callbacks |
| Easyship direct (`easyship_native`) | Native rates, fixed-service label purchase, confirmed cancellation and polling | Merchant acceptance; COD/reverse and native callbacks not enabled |
| DHL Express direct (`dhl_express_native`) | Native account rates, labels, optional pickup and polling; supplied official 3.4.1 schema reviewed | Merchant acceptance; COD/reverse disabled; shipment void requires DHL support |
| Australia Post direct (`australia_post_native`) | Domestic AUD rates, account checks, order manifestation, label generation and tracking polling | Carrier technical validation; international/reverse/COD disabled; manifested void requires carrier support |
| Existing 13 named bridge codes | Existing HTTP bridge adapters retained | Other native carrier implementations remain outstanding; working middleware is required for these codes |
| Manual shipping | Internal tracking/printable manual label | Does not purchase carrier postage |
| WhatsApp / SMS / FCM / SMTP / OTP / AI / storage / currency | External transports exist | Full official-version parity and live delivery are not covered by this focused test run |

## Official sources consulted

- Paymob refund: https://developers.paymob.com/paymob-docs/developers/manage-payment-apis/refund
- Paymob callbacks: https://developers.paymob.com/paymob-docs/developers/webhook-callbacks-and-hmac/transaction-callbacks
- Shiprocket: https://apidocs.shiprocket.in/ and https://support.shiprocket.in/support/solutions/articles/43000337456-shiprocket-api-document-helpsheet
- Delhivery portal: https://help.delhivery.com/home/docs/client-developer-portal-1
- Razorpay: https://razorpay.com/docs/api/refunds/create-normal
- Stripe: https://docs.stripe.com/api/checkout/sessions/create
- PayPal: https://developer.paypal.com/api/orders/v2 and https://developer.paypal.com/api/payments/v2
- PhonePe official SDK: https://github.com/PhonePe/phonepe-pg-sdk-python
- Paystack: https://paystack.com/docs/api/refund/
- Flutterwave: https://developer.flutterwave.com/api/transactions/transaction-refund
- SSLCommerz: https://developer.sslcommerz.com/docs.html
- LiqPay: https://www.liqpay.ua/doc/api/internet_acquiring/refund
- PayTabs: https://support.paytabs.com/en/support/solutions/articles/60000980533-7-4-managed-form-apis-refund-transaction
- SenangPay: https://api-guide.senangpay.my/
- Shippo: https://docs.goshippo.com/guides/choose-your-api-workflow
- Easyship: https://developers.easyship.com/reference/shipments_create
- EasyPost: https://docs.easypost.com/guides/tracking-guide?lang=python
- Sendcloud: https://sendcloud.dev/docs/archive/shipping/create-a-parcel
- USPS: https://developers.usps.com/apis
- Royal Mail: https://developer.royalmail.net/start
- Australia Post: https://developers.auspost.com.au/content/apis/registration/shipping-tracking.html

## Validation

113 focused adapter/contract tests passed, including native Shiprocket, EasyPost, Shippo, Easyship, DHL, Australia Post, durable forward/return journals and documented webhook authentication. These mock transport responses and do not prove provider acceptance. Ruff passed on changed Python files. `manage.py check` passed. Admin Operations TypeScript and scoped ESLint passed. An isolated-output Next.js production build passed; build configuration and generated configuration files were restored afterward. The initial restricted-network attempt failed to download Google Fonts; the network-enabled build passed.

## New files

- `apps/shipping/providers/native.py`
- `apps/shipping/providers/shiprocket.py`
- `apps/shipping/tests/test_native_shiprocket.py`
- `docs/shiprocket-native.md`
- `apps/payments/tests/test_paymob_refund.py`
- `apps/shipping/tests/test_http_contract.py`
- `apps/engagement/tests/test_bridge_acknowledgement.py`
- `docs/integration-verification-2026-12-21.md`

## Outstanding native work (not complete)

Native adapters for Delhivery, Canada Post, USPS, Royal Mail and Sendcloud remain unimplemented. Public documentation research is not an implementation or acceptance test. Their existing named bridge codes still require compatible middleware.

DTDC and XpressBees native booking contracts are unavailable in this session. The supplied AfterShip links document AfterShip tracking, not the carriers' own rate/booking/label contracts. The user confirmed these carriers do not provide official docs. No guessed direct adapter or fake successful booking has been added. An AfterShip integration has not been substituted without changing the agreed scope.

DHL source: user-supplied `dpdhl-express-api-3.4.1.yaml`. The original remains unchanged. The public portal rejected automated reads; analysis used the supplied schema. Existing examples show an older export object, but version 3.4.1's schema requires `content.exportDeclarations` as an array; the implementation follows that array schema.

Additional guides: `easypost-shippo-native.md`, `easyship-native.md`, `dhl-express-native.md`, `australia-post-native.md`. This release contains six native adapters with the documented limits. All-native completion is not claimed; the user authorized publishing this current scope separately.
