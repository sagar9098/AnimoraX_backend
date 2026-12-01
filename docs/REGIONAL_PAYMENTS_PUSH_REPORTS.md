# Regional payments, web push and reports

## Payment setup

Run `python manage.py migrate` and `python manage.py seed_payment_gateways`.
New gateways are inactive; the command preserves existing configurations.
Use Admin > Payments to select a gateway, country/currency restrictions, sandbox
mode and credential environment-variable names. Gateway options are editable JSON.
Only variable names are stored in provider records. Secret values stay in Django.

Set `callback_url` to the public HTTPS Django endpoint
`https://api.example/api/v1/payments/callbacks/PROVIDER_CODE/`, using the actual
provider record code. Keep `return_url` pointed at the store, such as
`https://store.example/account/orders/{order_id}`. Callbacks authenticate/reconcile
payments; browser redirects alone never mark an order paid.

| Adapter | Key ID environment value | Secret environment value | Additional options |
| --- | --- | --- | --- |
| bkash | unused | JSON with app_key, app_secret, username, password | sandbox; BDT only, tokenized v1.2.0-beta |
| sslcommerz | store ID | store password | sandbox; query API checks transaction, original currency/amount and risk flag |
| liqpay | public key | private key | API v7, SHA3-256 signatures, signed POST checkout bridge |
| paytabs | profile ID | server key | region: global, sa, ae, eg, om or jo |
| paymob | public key | secret key | region: eg, om, sa or ae; payment_methods: positive integer integration IDs; billing_country: three-letter country code |
| paytm | merchant MID | merchant key | sandbox; website_name matching merchant account; INR |
| senangpay | numeric merchant ID | secret key | sandbox; MYR; configure callback URL in merchant dashboard and select SHA256 hashing |

Paymob additionally requires the HMAC secret in the configured webhook-secret
environment variable. Other regional adapters use their API credential/signature
or server-side transaction query; their webhook-variable field is retained for
configuration consistency but does not require a separate secret value.

Paymob and senangPay finalize from authenticated callbacks; the customer can
refresh their order after checkout. Automated refunds are implemented for bKash,
SSLCOMMERZ, LiqPay, PayTabs and Paytm. Pending refunds remain pending until confirmed;
refunds for Paymob and senangPay currently require the merchant dashboard.
Do not treat a submitted refund as a completed transfer.

Official protocol references:
[SSLCOMMERZ](https://sandbox-gw.sslcommerz.com/docs),
[bKash example](https://github.com/bKash-HSL/Checkout-URL-PHP),
[LiqPay](https://www.liqpay.ua/doc/api/internet_acquiring/checkout),
[PayTabs](https://support.paytabs.com/en/support/solutions/articles/60000718961-how-to-verify-the-response-received-from-paytabs-signature-verification-),
[Paymob](https://developers.paymob.com/paymob-docs/developers/webhook-callbacks-and-hmac/hmac),
[Paytm](https://www.paytmpayments.com/docs/jscheckout-verify-payment),
[senangPay](https://github.com/senangpay/api_catalog).

## Direct Firebase web push

Admin > Business tools > Integrations configures the Firebase web project/app,
sender ID, public web API key and public VAPID key. The service-account JSON lives
only in Django's `FIREBASE_SERVICE_ACCOUNT_JSON` (or the configured variable).
Enable the Firebase Cloud Messaging API for that project and grant the account
permission to send messages. A public web API key/VAPID key is client configuration;
the service account private key is never served to Next.js or the browser.

Authenticated users opt in at `/notifications`, using HTTPS or localhost.
The browser registers `/firebase-messaging-sw.js`; registration tokens are stored
per user, never returned through public configuration. Disabling a device removes
its subscription. Logging out deactivates that account's registered devices.

Choose the push channel for templates in Admin > Operations, or create a push
broadcast in Business tools. Schedule workers to run:

```
python manage.py process_marketplace_events
python manage.py process_notifications --retry-failed
```

Delivery uses FCM HTTP v1 with OAuth service-account JWTs, token caching, per-device
receipts, retry of failed devices, and invalid-token deactivation. The existing
HTTP push bridge remains the fallback while direct Firebase is disabled.
Background notifications open the private notifications page.
[Firebase setup](https://firebase.google.com/docs/cloud-messaging/web/get-started)
and [HTTP v1](https://firebase.google.com/docs/cloud-messaging/send/v1-api).

## Specialized reports

Admin and seller Reports include tax, customers, wishlist and expenses alongside
sales/products/stock/earnings. JSON and CSV share date/currency filters where
applicable. Seller queries only include their own store.

Tax uses immutable invoice totals: CGST, SGST, IGST and supply type, separating
issued/cancelled invoices. It is an invoice summary, not a tax return or a net
credit-note ledger. Customer totals are order values (including pending/cancelled
orders), not a claim of collected revenue. Wishlist counts show present
saved items, optionally filtered by when they were added.

Operating expenses are manually recorded with owner, receipt reference, date,
category, amount and store currency. References cannot be duplicated per owner;
records cannot be edited or deleted. This report does not infer procurement cost
or profit from retail prices.

## Verification boundary

Automated tests use mocked official transport responses and check signing,
amount/currency/reference integrity, role isolation, retry/idempotency and reports.
Real merchant checkout/refund acceptance and an actual browser push require the
operator's merchant/Firebase credentials and public HTTPS callbacks.
