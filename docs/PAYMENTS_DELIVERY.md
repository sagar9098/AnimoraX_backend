# Hosted payments and delivery verification

## Additional hosted gateways

Paystack, Flutterwave v3 Standard and Mercado Pago Checkout Pro (Preferences API)
support hosted checkout, server-side verification, authenticated webhooks and
refunds. Existing gateways remain available. Run:

```powershell
python manage.py migrate
python manage.py seed_payment_gateways
```

The command creates inactive provider entries and preserves existing settings.
In Admin > Payments, configure the return URL, country/currency scopes and
environment-variable references before activating a provider. The return URL
can be `https://your-store.example/account/orders/{order_id}`. Gateway availability
depends on the merchant account and country; narrow the seeded scopes to those
approved for your account. Changing store currency does not convert existing prices.

Set actual credentials only on Django's server:

| Gateway | API credential variable | Webhook variable |
| --- | --- | --- |
| Paystack | PAYSTACK_SECRET_KEY | PAYSTACK_WEBHOOK_SECRET |
| Flutterwave | FLUTTERWAVE_SECRET_KEY | FLUTTERWAVE_WEBHOOK_SECRET |
| Mercado Pago | MERCADOPAGO_SECRET_KEY | MERCADOPAGO_WEBHOOK_SECRET |

For Mercado Pago the API credential is the access token. For Flutterwave the
webhook credential is the dashboard secret hash. Paystack supports its modern
timestamped signing secret and legacy API-key HMAC signatures. For legacy-only
Paystack accounts, the webhook reference may point to PAYSTACK_SECRET_KEY.

Configure dashboard webhooks to:
`https://api.example/api/v1/payments/webhooks/<provider-code>/`.
Mercado Pago must preserve the `data.id` query parameter and `X-Request-Id` header.
For Mercado Pago test checkout, set `configuration.sandbox=true` through Django
Admin/API, or select the sandbox option in Admin > Payments. Test/production keys
must match the merchant account mode. Never put these keys in Next.js env files.

Paystack and Flutterwave refunds can be asynchronous. Pending requests remain
pending until a successful refund webhook arrives; they are not treated as paid
out on initiation. Live payment/refund acceptance still requires merchant keys.

Official contracts:
- https://paystack.com/docs/api/transaction/
- https://paystack.com/docs/payments/webhooks/
- https://paystack.com/docs/api/refund/
- https://developer.flutterwave.com/docs/collections-inflow/flutterwave-standard
- https://developer.flutterwave.com/api/v3/openapi.json
- https://www.mercadopago.com/developers/en/docs/checkout-pro/overview
- https://www.mercadopago.com/developers/en/docs/your-integrations/notifications/webhooks

## Delivery verification

New shipments require a customer delivery code by default. Existing shipments
retain their previous policy. Set DELIVERY_VERIFICATION_REQUIRED=false on Django
to disable the requirement for newly created shipments.

1. When out for delivery, the customer opens Account > Orders > order details
   and selects Get delivery code. Only the purchasing customer can retrieve it.
2. After receiving the package, the customer shares the six-digit code with the
   representative. The seller enters it in Seller > Orders; an authorized admin
   can also verify it in Operations.
3. Successful verification marks the shipment delivered and synchronizes seller
   and parent order status. Carrier webhooks cannot bypass the requirement.

Codes expire after ten minutes, have five attempts, and can be replaced after
60 seconds. A resend does not reset the guessing limit within the active window.
Only hashes are stored; code responses are not cached. Codes are retrieved in
the authenticated customer website; this flow does not send SMS/email codes or
verify GPS coordinates. Mobile login OTP is a separate feature.

API actions:
- POST /api/v1/shipping/shipments/{id}/delivery-code/ (customer)
- POST /api/v1/seller/shipments/{id}/verify-delivery/ (own seller)
- POST /api/v1/admin/shipping/shipments/{id}/verify-delivery/ (authorized admin)

Verification body: `{"code":"123456"}`. Neither seller nor admin list/detail
responses expose the code, its hash or attempt state.


## In-place order quantity adjustments (2026-12-02)

Customer endpoints: `marketplace/order-reductions/` (create/list/retrieve) and
`/{id}/original-invoice/?invoice={invoice_id}` (private historical PDF).
Admin endpoints: `admin/marketplace/order-reductions/` and `/{id}/review/`.
Review accepts approve/finalize/reject, note and optional completed manual-refund
reference. Delegated payments administrators have access to these financial routes.

The original order ID and primary gateway capture stay unchanged. Before
fulfilment, buyers can change positive quantities of existing physical items.
Original unit prices and delivery charges remain; added units do not multiply
previously granted promotion/coupon totals. Removed items or downloaded/digital
products use the existing replacement/return workflows instead. Do not combine
increases with a net refund in one request.

For a lower total, only the difference is refunded. An uncertain provider outcome
keeps the order on hold, preserves the refund link and reserves refundable funds;
a verified callback can be finalized without issuing a second refund. A rejection
before payment restores the original confirmed state.

For a higher total, explicit buyer wallet consent and a maximum extra-debit cap
are enforced server-side before holding the order. Existing gateway funding can
prefill the exact difference from the order page. Admin approval debits verified
wallet funds and applies the quantity change atomically. If funds or stock are
insufficient, the debit and inventory changes roll back. This is gateway-funded
wallet settlement, not a standalone second card capture on the original payment.

Committed consent/proposals are immutable. Original item, payment and invoice
snapshots remain in the adjustment record. Stock allocations are restored and
re-consumed for the new quantities. Item, seller, order and tax snapshots balance;
revised invoices obtain fresh sequence numbers while historical PDFs stay
available to the buyer and authorized financial administrators.

Refunds after an increase split supplemental wallet credit from the original
provider refund. `Refund.wallet_amount` records the supplemental share, and the
provider is called only for `amount - wallet_amount`. Signed refund callbacks must
match that provider portion. Wallet credit is released once after verified refund
completion; pending portions cannot be refunded again under a new key.

Validation: 81 MySQL tests passed across payment, webhook, return, finance,
quantity-change and paid-revision suites; 48 frontend tests passed. TypeScript,
ESLint, changed-file Ruff, Django checks and migration drift checks passed.
New MySQL migrations were applied. Live provider and full browser acceptance
remain separate; no real payment/refund was sent by these tests.


## Standalone extra gateway capture (2026-12-02)

The earlier wallet-only increase limitation above is superseded: buyers can now
select a standalone hosted gateway charge. The receipt belongs to the original
order change; neither a wallet top-up nor a wallet credit/debit is created.
Original gateway captures and order IDs remain unchanged.

The buyer submits `extra_payment_method: gateway`, explicit
`gateway_extra_consent`, and `maximum_additional_amount`. After admin approval
reserves the additional stock, POST
`marketplace/order-reductions/{id}/gateway-payment/` with only the provider code.
The backend derives the exact amount/currency from immutable consent; caller
amount overrides are rejected. Hosted checkout returns to the same order page.
POST `.../{id}/verify-gateway-payment/` or a signed existing gateway callback
verifies capture and applies the change. The gateway selector shows supported
hosted adapters; the separate Razorpay SDK checkout is not used by this flow.

A unique extra-charge receipt binds provider/order/payment references, amount,
currency and capture time. Repeated requests return the same checkout. Unknown
initialization outcomes are not automatically charged again. Stock stays held
while an external payment outcome is uncertain; rejection releases holds only
before an external checkout has been created. A verified capture survives an
invoice/application failure and can be finalized without recharging.

Refunds reserve parts across the original payment and supplemental captures before
provider I/O. Each provider receives only its own portion; `supplemental_amount`
and gateway refund-part receipts keep the allocation explicit. Completion waits
for every provider component and never credits a wallet for a direct-gateway
portion. Signed component callbacks validate provider amount/currency, tolerate
identical failed-event retries after reference-persistence races, and process
legitimate existing extra-payment receipts even if new checkout at that provider
has been disabled. The original-method replacement flow refunds the aggregate
captured balance, not just the first capture.

Focused validation: 8 standalone-feature tests passed, covering direct checkout
without wallets, backend amount validation, stock release, capture/replay,
component refunds, callback races, durable recovery and replacement after an
extra capture. A deterministic cart-item tie-break fixed an intermittent quote
comparison error encountered in setup. TypeScript and ESLint for the changed
order component passed. The full application suite was intentionally not rerun.
MySQL migrations were applied; live merchant acceptance remains pending.
