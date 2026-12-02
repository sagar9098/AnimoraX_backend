# Remaining functionality - task tracker

Updated: 2026-12-02 (Asia/Calcutta).

Checked tasks mean the described code and interfaces are implemented, with the
verification recorded below. Live-provider and browser acceptance are separate
unchecked tasks. This checklist is not a percentage or a full-parity claim.

## Completed implementation tasks

- [x] Multi-turn AI context, owned conversation history/deletion, paginated UI and
  stable MySQL message ordering.
- [x] Digital creators, publishers, metadata and after-sale files: admin/store
  controls, seller isolation and scanned-file ownership checks.
- [x] Customer search history/removal and personal recommendation screen.
- [x] Delivery availability, location updates and emergency-contact controls.
- [x] Editorial visits, inactive-category filtering and page crawler controls.
- [x] Private translated drafts and scheduled publication.
- [x] Confirmed-subscriber newsletter campaigns, unsubscribe links, recipient
  claims and delivery logs; uncertain sends are not automatically replayed.
- [x] Email social/policy links and visibility controls.
- [x] Tax-payer configuration, included-tax handling and order snapshots.
- [x] Shipping/free-delivery coupons and seller/platform funding snapshots.
- [x] Per-item refund commission and platform-coupon credit reversal.
- [x] Opt-in online checkout currency, locked exchange rate, balanced item/seller
  totals and currency-scoped payout/report controls. Alternate checkout supports
  enabled two-decimal currencies with online payment; wallet/COD stay in base
  currency. Rewards and delivery fees retain their base-currency units.
- [x] Captured-order full-refund/replacement workflow with explicit buyer consent,
  admin review, stock restoration and separate replacement payment.
- [x] Refund key matching and uncertain-outcome reservation/recovery safeguards.
- [x] MySQL migrations for the implemented features applied locally.

## Wallet difference milestone - complete

- [x] Buyer chooses original-method refund or explicit store-credit settlement.
- [x] Additional cost is paid from verified wallet funds; a reduced total leaves
  the difference in the buyer's wallet. Existing gateway funding can add money.
- [x] Backend enforces explicit store-credit consent, base currency, wallet enablement
  and the buyer's maximum additional debit; pending refunds block a new revision.
- [x] Admin review, immutable replacement history, refund destination and spending cap.
- [x] Insufficient funds, price above consented cap, or unavailable stock roll back
  credit, refund, order and inventory changes together.
- [x] Repeat settlement and later replacement refund are tested for single execution.
- [x] MySQL migrations applied; 12 focused tests passed; frontend typecheck/lint passed.

This mode creates a replacement order and returns store credit. It does not refund
only the difference to the original card/bank, nor edit the original order in place.
Previous coupons are not automatically reapplied to the replacement. New prices
and delivery rates apply within the buyer-approved extra-debit cap.

## Pending implementation tasks

- [ ] In-place editing of a captured order while preserving its payment,
  inventory, tax, seller-ledger and invoice history.
- [ ] Collect only an increased order amount through a verified payment flow.
- [ ] Refund only a reduced order amount and reconcile the edited order.
- [x] Connect buyer/admin wallet-difference interfaces and verify rollback, repeat
  settlement and refund-after-replacement scenarios.
- [ ] Complete equivalent direct gateway/in-place settlement and callback recovery.

## Optional modules still absent

- [ ] Auction bidding, entry fees, winners and settlements.
- [ ] Full tenant-domain website Builder.

The supplied reference archive lacks complete source for these two modules.
Mobile applications remain excluded from this work.

## Pending acceptance tasks

- [ ] Live merchant payments/refunds and carrier rate/label acceptance.
- [ ] Live outbound email, AI and ERP acceptance with configured accounts.
- [ ] Complete browser acceptance of the new customer, seller and admin journeys.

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
