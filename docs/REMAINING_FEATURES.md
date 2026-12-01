# Remaining functionality ? 2026-12-01

## Implemented in the latest update

- AI conversations: bounded multi-turn context, private saved history/deletion,
  paginated UI and stable message sequence on MySQL.
- Digital catalogue: admin/store-scoped creator, publisher, metadata and after-sale
  file management; seller isolation and scanned-file ownership checks.
- Customer activity/recommendation page and delivery availability, location and
  emergency-contact controls.
- Editorial: public visit counting, inactive-category filtering, per-page crawler
  controls, private translated drafts and scheduled publication.
- Newsletter campaigns for confirmed subscribers with unsubscribe links,
  per-recipient claims and recorded delivery outcomes; no automatic replay of
  uncertain sends. Email templates have social/policy links and visibility flags.
- Taxes: customer/seller payer setting, included-tax handling and snapshots.
- Shipping/free-delivery coupons, seller/platform funding snapshots, per-item
  refund commission reversal and platform-coupon credit reversal.
- Optional online checkout currency with locked exchange-rate/base-price snapshot,
  balanced seller/item totals and currency-scoped payouts/report controls.
  Alternate checkout requires an enabled two-decimal currency and online payment.
  Wallet/COD remain in base currency; rewards/delivery fees keep base-currency units.

## Still incomplete ? do not advertise as finished

Paid order changes currently use full-refund-and-repurchase. Editing a captured
order with only an additional gateway charge or a partial difference refund is
not implemented. This needs payment/invoice/refund reconciliation beyond the
existing one-payment-per-order model.

Auction and a full tenant-domain Builder are also absent. Their complete module
source was not supplied in the reference archive. Mobile apps remain excluded.

## Verification and operations

- Latest MySQL targeted access/feature suite: 11 passed.
- Broader changed-area suite: 23 passed; its remaining assertion compared decimal
  string formatting (`25` versus MySQL `25.00`). Corrected to compare numeric value;
  the affected delivery tests then passed in the 11-test suite.
- Frontend TypeScript, ESLint and 48 unit tests passed before the final minor UI
  wiring. Final TypeScript/lint are checked before pushing this update.
- New MySQL migrations applied; no local data was replaced or reseeded.
- Existing `process_marketplace_events` worker now also publishes scheduled
  translated drafts and sends due newsletter campaigns. Schedule it once per
  minute with real outbound email configured. No campaign was sent by this work.
- Real merchant/carrier/email/AI/ERP acceptance and complete browser acceptance
  remain unverified. Tests used isolated MySQL and mocked/local transports.
- Overall parity is not 100%; no percentage is established by table counts.

## Refund reconciliation hardening

- Refund idempotency keys bind the payment, amount, reason and manual reference.
- Uncertain transport/invalid provider outcomes stay pending and reserve the
  refundable balance. A new key cannot trigger a second refund of that balance.
- Paid revisions retain the pending refund link after an uncertain outcome;
  verified provider completion can be finalized without repeating the refund.
- MySQL checks: payment/paid-revision regression 16 passed, recovery suite 4 passed.
  These batches overlap. No real merchant refund was initiated by these tests.
- This does not implement difference-only extra charges or in-place paid edits.
