# Main application calculation audit - 24 December 2026

Scope: main backend, not the separate Codester edition. Cart and selected-product coupons, orders/checkout, returns, seller finance/exports, payments/refund reconciliation, POS sales, named taxes, order reductions/revisions, currency settings/conversion and shipping were exercised through existing service/API tests.

Fixes:

1. Proportional merchandise coupon shares previously rounded each early line independently, assigning a potentially negative remainder to the final line (for example 0.02 across four equal lines). Added deterministic largest-remainder cent allocation. Shares remain nonnegative and sum exactly to the coupon amount.
2. Shipping coupons used the same unsafe remainder pattern across sellers. They now use the shared cent allocator.
3. A partially refunded seller order could not accept another return for remaining quantities. Such orders now remain eligible subject to existing return-window and quantity checks.
4. Separately rounded partial returns could over/under-refund a line. Amounts now reconcile cumulative reserved quantities and previously reserved refund amounts, bounded by the original line total. A regression checks a 0.05 line returned in two parts as 0.03 + 0.02.
5. Fully refunded seller-order status previously compared only the current return amount against the seller merchandise total. It now compares cumulative processed return-refund amounts.

Verification:

- Initial migrated-database suite: 128 passed.
- Discount allocation regression cases: 6 passed.
- Follow-up migrated-database suite after coupon changes: 134 passed.
- Final schema-created disposable database suite including new return regression: 135 passed (`--nomigrations`; this final run does not validate data migrations).
- Django system checks, scoped Ruff and diff whitespace checks passed.
- Test entitlement used ephemeral signing keys and a signed test-only installation token; production licence middleware remained enabled.

No production database was changed. Gateway tests use local test/mock behaviour, not real money movement; carrier/service acceptance and real currency feed delivery were not verified. Browser/mobile totals were not independently exercised in this audit. These results cover the named suite and regression cases, not every possible monetary scenario.

Changed source files: `apps/carts/services/pricing.py`, `apps/checkout/services/quote.py`, `apps/returns/services.py`.
New test file: `apps/carts/tests/test_discount_allocation.py`; existing return tests extended.
No schema migration is required. Separate Codester/Premium directories and distribution ZIPs were not refreshed. No commit or push performed.
