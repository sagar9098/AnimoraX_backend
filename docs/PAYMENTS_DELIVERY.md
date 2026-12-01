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
