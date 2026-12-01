# Business tools and seller workspace

The customer website, seller workspace and admin share Django business policies.
Mobile apps are not part of this implementation.

## Administration

Open `/admin/marketplace` (or `marketplace` under the configured workspace URL).

- Business: single/multiple sellers, in-house seller, seller registration,
  approval policy, maintenance, checkout methods, minimum purchase, wallets,
  rewards, wholesale, downloads, comparison, conversations and verification.
- Content: publish/schedule pages, blog posts and FAQs with SEO fields.
- Coupons: platform or seller-specific discounts. A seller coupon cannot
  discount another store's items in a mixed cart.
- Campaigns: scoped discounts with schedules, quantity requirements and priority.
- Wallets: reasoned administrator credits/debits and immutable transaction history.
- Withdrawals: configure methods, approve/reject requests and record completed
  payout references. Requests reserve earnings; rejected requests release them.
- Offline payments: configure bank/manual payment instructions and review
  customer references before confirming payment and consuming reserved inventory.
- Catalogue: create/edit products and variants, upload scanned product images,
  and publish/archive products. Publishing checks submission requirements.
- Broadcasts: schedule in-app/email/SMS/push announcements.
- Integrations: configure AI and Google sign-in using Django environment-variable
  references. Credential values never belong in Next.js.
- Reports: sales, products, stock and earnings with CSV export.
- POS: counter cash sales use checkout pricing, tax, inventory, invoices and ledger.

Only unrestricted administrators may change business/integration settings.
Delegated admins need the `marketplace` permission to access these tools.

## Seller workspace

`/seller` now has a shared responsive sidebar layout. Existing product, stock,
order, shipping, return, KYC and finance pages remain connected.

Additional routes: `/seller/settings`, `/seller/coupons`, `/seller/wholesale`,
`/seller/digital`, `/seller/messages`, `/seller/withdrawals`, `/seller/pos`,
`/seller/reports` and `/seller/ai`.

Store closure/vacation blocks new purchases while preserving existing orders.
Single-seller mode exposes only the chosen in-house seller's public catalogue.
Customers may apply at `/become-seller` when registration is open.

## Customer workflows

- `/account/wallet`: hosted top-ups, rewards conversion, balance and history.
- `/account/downloads`: captured, unrefunded digital purchases with expiry/limits.
- `/account/messages`: private store conversations.
- `/account/follows`: followed stores and restock alerts.
- `/compare`: compare up to four signed-in customer products.
- `/stores`, `/stores/{slug}`: public stores, following and conversations.
- `/blog`, `/blog/{slug}`, `/pages/{slug}`, `/faq`: published CMS content.
- `/assistant`: configured catalogue-grounded shopping assistance.

Wallet payments are fully prepaid and cancellation credits the original wallet
once. POS cash and offline transfers are not credited to a wallet automatically:
refund processing requires a completed cash/bank payout reference. Seller return
processing and Admin > Payments both accept this reference.

Digital files use purpose `digital_product`, allow PDF/ZIP and must pass the
existing upload scanner. Buyers receive an authorized download, never the
underlying media asset identifier. Access is disabled after refunds/cancellation.
ZIP scanning in production requires the configured external malware scanner.

## Workers and integrations

Run these as supervised recurring jobs:

```powershell
python manage.py process_marketplace_events
python manage.py process_notifications
```

The first queues scheduled broadcasts and restock events; the second performs
notification delivery/retries using the existing SMTP/HTTPS transports. Configure
channel providers before sending email/SMS/push. Do not claim mobile push delivery
without its transport/device registration integration.

AI uses the Responses API, strict JSON output and an admin-selected model. Set
`COMMERCE_AI_KEY` on Django, select a compatible model in admin and enable desired
tools. Drafts require review; they do not automatically publish products.

Google sign-in uses authorization code + PKCE, signed ID-token validation,
browser-bound one-use state and HttpOnly session cookies. Configure the OAuth
client and `https://your-store.example/api/auth/google/callback`. Set
`GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` on Django. Staff/seller accounts use
password sign-in. Live OAuth/provider acceptance is not established by mock tests.

Wallet top-ups support the existing hosted adapters. Manual/Razorpay inline
top-ups are not exposed. Country/currency availability remains merchant-specific.
Changing store currency does not convert existing catalogue prices or balances.

## Remaining scope

This is not a claim of complete reference feature parity. Further social providers, bot protection,
complex variant CSV imports, stock-clearance-specific workflows, advanced ERP integration,
and full notification-template/provider setup screens remain separate work.
Auction/vendor-site-builder add-ons and apps are not implemented here.

See `docs/WEB_FEATURE_IMPLEMENTATION.md` in the workspace for the full inventory.

## Delivery staff and bulk catalogue

Enable delivery staff in Admin > Business tools > Business. Configure the fee per
completed delivery and withdrawal minimum. Assign active delivery_partner users
through the Delivery tab; seller assignments are restricted to their own orders.
Staff use `/delivery` for status updates, customer OTP handover, COD confirmation,
earnings and payout requests. Admin records cash receipt references and reviews
payouts separately. Split COD shipments require allocation before assignment.

Bulk catalogue tools appear under the admin Catalogue tab and seller Store settings.
Download the CSV template, preview validation, then confirm import. Batches are
atomic and retried using an idempotency key. Limit: 500 simple products, 2 MB UTF-8.
Images, stock and attribute combinations continue through their existing editors.

Regional payment adapters, direct Firebase web push and specialized reports are
implemented. See [configuration and verification details](REGIONAL_PAYMENTS_PUSH_REPORTS.md)
for merchant keys, callback URLs, Firebase setup and current refund/report limits.
