# Remaining functionality

Updated: 2026-12-02 (Asia/Calcutta), after implementation. No tests were run.

Only unfinished tasks are listed below.

Evidence and exact limits: [REFERENCE_PARITY_RECHECK.md](REFERENCE_PARITY_RECHECK.md).
This is a verified backlog, not a claim of complete parity or an exhaustive
percentage score. Remove each task only after its actual completion.

## Correctness and operations

- [ ] R01: Restore configured Redis connectivity; PING and TCP timed out during this audit.
- [ ] R03: Reconcile abandoned/expired extra-payment checkouts and safely release held stock, including late-capture handling.

## Functionality still partial

- [ ] F01: Native carrier authentication and rate/shipment/label/tracking/return mappings, or a supplied compatible HTTP bridge.
- [ ] F02: Full scoped admin/seller order editing: add/change variants, remove lines and reconcile totals/payments; current in-place flow only changes existing physical quantities.
- [ ] F03: POS held carts/resume and non-cash payment workflows.

## Acceptance still pending

- [ ] Live merchant payments/refunds and carrier rate/label acceptance.
- [ ] Live email, social login, web push, AI, ERP and analytics acceptance with configured accounts and scheduled workers.
- [ ] Dashboard-required refund reconciliation and acceptance for gateways without automatic refunds.
- [ ] Complete browser acceptance of the new customer, seller and admin journeys.

## Optional modules not implemented

- [ ] Auction bidding, entry fees, winners and settlements.
- [ ] Full tenant-domain website Builder.

The supplied reference archive lacks complete source for these two modules.
Mobile applications remain excluded from this work.
