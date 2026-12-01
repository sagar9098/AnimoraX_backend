> Latest status: see REMAINING_FEATURES.md. The older gap list below is historical.

# Web feature implementation status — 2026-12-01

This follows `DATABASE_GAP_AUDIT.md`. It records implemented behavior and remaining
work; it does not claim complete reference parity. Mobile apps are excluded.

## Cleanup

Removed 42 generated cache/test/log files, recorded in `cleanup-20261130.json`.
Preserved database backups, source, product photos, release packages and local
runtime dependencies. Pre-change database backup:
`backend/private_media/backups/before-parity-fixes-20261130.json.bak`.

## Connected features

| Audit capability | Current behavior |
| --- | --- |
| Guest checkout | Separate inactive guest identities; no account login granted. COD/online checkout, separate billing, private cookie/token order access, hosted payment return routes, payment verification/retry. Hashed cart secret plus signed access; expiry and throttling. |
| Review replies | Buyer/product seller/admin may reply to approved reviews; author/admin edit/removal; seller isolation; public replies on product pages and seller/admin review management. |
| Billing | Separate owned billing selection, immutable quote/order snapshots, invoice recipient uses billing details; optional validated address coordinates. |
| Newsletter | Consent, email confirmation, signed unsubscribe, throttled signup, private subscriber admin list and unsubscribe action. Unconfirmed addresses are not subscribers. |
| Currency | Admin exchange-rate records and display precision; display selector on desktop header/product prices; backend conversion quote. Checkout and historical payments remain in the store's base currency. |
| Funding bonuses | Scheduled fixed/percentage campaigns, minimum funding, bonus cap, priority and currency; bonus snapshotted before hosted funding and credited only on verified capture. |
| Referral incentive | Configured first-customer discount type/value/validity; line allocation before tax/coupon, expiry, first-order enforcement, locked checkout and consumed-order tracking. |
| Payment/payout fields | Admin-defined typed required fields; backend rejects unknown/nonfinite/invalid values; method schema snapshots; saved seller payout profiles with ownership/default handling. |
| Taxes | Named components by category/country/state with inclusive/exclusive pricing; backend line balancing, immutable order tax component snapshots, existing GST invoice split preserved. |
| Coupon targeting | Specific-customer coupons and explicit seller/platform funding; sellers cannot charge their discounts to the platform. Platform credit appears in seller sale-ledger metadata. |
| Category shipping | Flat category charge or quantity-based charge, store/currency ownership, opt-in shipping method kind. Inactive example methods no longer suppress provider fallback. |
| Delivery estimate changes | Scoped seller/admin endpoint, reason, previous/new ETA, immutable history and idempotent retries; history exposed with shipments. Seller order form connected. |
| Editorial | Private drafts alongside public content, optimistic concurrency, publish action and preserved previous revision; blog categories/writer fields; product/content translation records and locale-aware public output. Draft data excluded from public serializers. |
| Digital catalogue | Authors, publishers, ISBN/language/edition, store-owned metadata and prepared files per sold digital item. Clean media claim and existing paid-download limits/revocation apply to assigned files. |
| AI accounting | Daily customer/seller quota, failed/completed usage records, shopping conversation/messages and private history APIs. No raw IP persisted; admin usage list. |
| ERP | Hashed, scoped tokens shown once; rotation/revocation; read-only order/product APIs; queued signed order webhooks with retries and worker claim. Public HTTPS targets only, checked-IP connection with TLS host verification; secrets remain environment references. |
| Analytics | GA4/Meta/Clarity tracking IDs configured by unrestricted admin. Visitor opt-in, revocation, private-route exclusion and no arbitrary uploaded script execution. |
| Error redirects | Missing-page counts, local-path redirect rules, loop/private/external destination rejection, scoped admin UI and cached lookup used by the frontend proxy. |
| Activity | Persistent per-customer search counts/history with bounded retention, view counters, private recommendation API with user-scoped cache keys. |
| Clearance placement | Home/store placement, dismissible once per browser, daily windows including overnight ranges; backend pricing honors the window. |
| Email design | HTTPS logo/banner/button, footer/branding settings, escaped HTML email alternative and template presentation snapshot for queued template notifications. |
| Delivery profiles | Store/admin-managed identity document and bank/contact profile, active/online state; delivery location and emergency-contact APIs with scoped access. |
| Order revisions | Eligible unpaid/COD orders can be replaced before fulfilment. Original order/items stay in history; inventory restoration/new order creation are atomic. Revision records actor, reason, previous snapshot and amount difference. Retry and rollback tests pass. |

## Still incomplete (updated 2026-12-01)

- Paid order edits now support an admin-reviewed full-refund-and-repurchase flow,
  with buyer consent and separate replacement payment. In-place extra-charge /
  partial-refund difference settlement remains absent. Live processor acceptance
  has not been established.
- Named-tax payer configuration, shipping/free-delivery coupon types and detailed
  funding-bearer reconciliation for every refund scenario are not complete.
- Guest digital email OTP and short-lived download grants are implemented;
  queued AI image generation, quota and explicit draft-image application are
  implemented. Their focused mocked-provider tests passed. Real email/provider
  acceptance and worker scheduling are still required. Multi-turn AI prompts
  remain absent.
- Editorial click counting, scheduled translated drafts, granular blog-level
  crawler settings, and category publication filtering need further work.
- Digital metadata/after-sale files are seller-owned; full delegated admin editing
  remains incomplete; guest verification is now connected.
- Activity recommendation endpoints, delivery location/emergency-contact APIs
  and AI conversation history need complete customer/staff web interfaces.
- Rich email social/page-link visibility controls, newsletter campaign delivery,
  and complete visual acceptance of every new journey remain outstanding.
- Auction and tenant-domain Builder modules remain unimplemented; the supplied
  archive lacks their full module source. No placeholder tables were added to
  claim those features exist.
- Live merchant, carrier, analytics, ERP, AI and outbound-email acceptance is not
  established by local fixture/mocked-provider tests.

## Verification

- MySQL: 173 registered models, 182 live tables; zero missing model columns,
  zero pending migrations; 283 foreign-key fields checked, zero orphan references.
- Broader backend regression: **89 passed** across marketplace, billing,
  engagement, shipping configuration and finance. Additional focused batches:
  tax/cart/order **30 passed**, ERP **2 passed**, order revisions **2 passed**,
  catalogue extras **3 passed** (suites overlap).
- Frontend: TypeScript and ESLint passed; **48 tests passed**.
- Browser: new admin tabs and mobile guest checkout rendered; screenshots under
  `qa-screenshots/admin-new-tools-dec01.png` and `guest-checkout-dec01.png`.
- Test database bootstrap now isolates Redis even when data migrations emit cache
  signals before function-scoped fixtures run.
- `database-comparison-inventory.json` was refreshed against live MySQL. Original
  reference schema facts remain in the same inventory.

## Operations

- Set `PUBLIC_SITE_URL` to the storefront's HTTPS origin for subscription and
  guest-order email links. No provider credential values belong in Next.js.
- Schedule `python manage.py dispatch_erp_webhooks --limit 100` only after a real
  ERP endpoint and signing-secret environment reference have been configured.
  Webhook consumers should deduplicate `X-AnimoraX-Event` and verify the HMAC of
  `timestamp + '.' + exact request body` using SHA-256.
- Revisit pending checkout quotes after installing the tax-snapshot migration;
  a quote generated under the previous pricing schema must be recalculated.
- Storefront legal/CMS demo content still needs business-specific replacement.

## MySQL-only cleanup (2026-12-01)

- Removed SQLite DB and all five legacy SQLite backups, obsolete SQLite importer,
  and generated caches; manifest: `cleanup-20261201.json`.
- Runtime rejects other DB engines. Local MySQL verified: 69 products, 70 orders,
  zero pending migrations. No MySQL rows or migration files were deleted.
- Browser-test configuration now uses a unique MySQL test database, with guarded
  creation/deletion. CI, staging and customer DB configuration use MySQL.
- This cleanup passed Django checks and frontend type checking. New MySQL browser
  tests and Docker/CI configuration were not executed in this cleanup.
- Earlier SQLite test results above are historical, not a new MySQL regression run.
