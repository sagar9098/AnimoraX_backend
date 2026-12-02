# Remaining functionality

Updated: 2026-12-02 (Asia/Calcutta).

This file lists unfinished work only. Completed implementation and test evidence
are recorded in `backend/docs/PAYMENTS_DELIVERY.md`.

## Implementation still pending

- [ ] Standalone additional gateway capture attached directly to the original
  order without wallet funding as an intermediate step. Current in-place
  increases require explicit consent and verified gateway-funded wallet credit.

## Acceptance still pending

- [ ] Live merchant payments/refunds and carrier rate/label acceptance.
- [ ] Live outbound email, AI and ERP acceptance with configured accounts.
- [ ] Complete browser acceptance of the new customer, seller and admin journeys.

## Optional modules not implemented

- [ ] Auction bidding, entry fees, winners and settlements.
- [ ] Full tenant-domain website Builder.

The supplied reference archive lacks complete source for these two modules.
Mobile applications remain excluded from this work.
