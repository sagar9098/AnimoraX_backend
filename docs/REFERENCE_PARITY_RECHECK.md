# Web functionality recheck

Checked: 2026-12-02 (Asia/Calcutta). Backend snapshot: `8bb077b`;
frontend snapshot: `8a3ed66`.

Implementation after this audit: R02, R04, R05, R06, F04, F05, F06 and F07 have code changes; no tests were run. See REMAINING_FEATURES.md for the current unfinished list. The findings below preserve the audit snapshot.

**Full reference parity is not complete.** This review found 13 actionable
issues/gaps, two previously identified optional modules, and outstanding external
acceptance. This is a reviewed backlog, not an exhaustive count of every possible
difference or a percentage-complete score.

## Evidence and limits

- Compared the supplied `Admin and web new install V16.5.zip` routes,
  controllers, services and installation SQL with current Django/Next.js source.
  The reference SQL contains 157 tables. Mobile apps are excluded.
- Read-only live MySQL introspection: **180 managed models, 189 tables, zero
  pending migrations, zero missing model columns**. This does not verify all
  constraints, existing row integrity, or business behavior.
- Configured Redis `PING` failed with `TimeoutError`; a second TCP connection
  probe also timed out. API caching is enabled. This is the current connection
  result from the audit process, not proof that Redis fails in every deployment.
- Effective schema-serving permissions are `AllowAny`.
- No full test suite, browser acceptance, Docker build, real payment, email,
  shipment, AI request, or database write was performed. Except for the live
  checks above, findings are source findings rather than reproduced HTTP bugs.
- Paths below are relative to `backend/` unless prefixed `frontend/`. Reference
  paths identify entries inside the supplied archive.

## Operational and correctness findings

| ID / priority | Trigger and impact | Evidence | Required work |
| --- | --- | --- | --- |
| R01 / P1 | Redis cannot currently be reached from this process. Cached reads cannot use their intended refresh/wait flow. The cache service translates Redis failures into 503; Redis-backed DRF throttling may fail separately. | Live `PING` and TCP timeouts; `apps/common/api_cache.py:59,218-223`; `config/settings/base.py:140-149` | Restore configured Redis connectivity, then check readiness and one cached endpoint. Do not disable single-flight protection merely to hide the outage. |
| R02 / P1 | Running the documented database backup command on the only supported runtime database reaches `Unsupported database engine`. Restore/verification also lack MySQL support. | `apps/common/management/commands/backup_database.py:45-77`; `restore_database.py:29-58`; `verify_database_backup.py:34-53`; `ops/backup.ps1` | Implement MySQL dump, verification and guarded restore; remove obsolete SQLite/PostgreSQL branches and correct installation/backup documentation. Native MySQL tooling can be used separately today. |
| R03 / P1 | A buyer starts an extra-payment checkout, then abandons it or the checkout expires. Added stock has no expiry, and admin rejection is blocked whenever an extra-charge row exists. A failed verification does not supply a cancellation/release transition. The order can remain frozen and stock reserved. | `apps/marketplace/gateway_order_changes.py:37-62,92-99,202`; `apps/marketplace/order_reductions.py:692-700`; `stock_holds` has no other recovery worker in the reviewed source | Add verified cancellation/expiry reconciliation and stock release, handling late capture safely. Do not release stock while a capture outcome is uncertain. |
| R04 / P2 | Named-tax validation adds all active rates in a category, including mutually exclusive country/state rules. Six separate state rules at 18% total 108%, so the sixth rule is rejected although only one applies at checkout. | `apps/marketplace/tax_policies.py:127-137`; runtime selection at `tax_components:16` chooses location-specific rules by code | Validate the rates that can apply together, using the same location and override semantics as checkout. |
| R05 / P2 | Carrier Test connection can return healthy with any nonempty configured credential when no health endpoint exists. No carrier request is made. | `apps/shipping/providers/configured_http.py:84-89`; `apps/shipping/commerce_api.py:135-149` | Return not verified when no probe exists, or perform a genuine authenticated provider probe. Distinguish configuration presence from connectivity. |
| R06 / P2 | Removing the root API index does not hide endpoint discovery: schema and Swagger routes remain registered with public permissions. This reveals API structure; it does not itself bypass protected business endpoints. | `config/urls.py:50-54`; `config/settings/base.py:387`; effective `SERVE_PERMISSIONS = [AllowAny]` | Restrict documentation to administrators or omit these routes in production if endpoint discovery must be private. |

## Confirmed missing or partial reference workflows

| ID | Area | Current behavior and remaining difference | Source evidence |
| --- | --- | --- | --- |
| F01 | Native shipping integrations | Named carriers are registered, but their classes inherit the same generic JSON-over-HTTP bridge. A merchant cannot assume that entering native DHL/postal/aggregator credentials is sufficient. Carrier-specific authentication, request/response mapping and acceptance remain required, or a separately deployed compatible bridge must be supplied. | `apps/shipping/providers/configured_http.py:244-292`; `providers/registry.py`; all named subclasses have no native implementation. This is also an outstanding earlier shipping requirement, not merely a reference comparison. |
| F02 | Full admin/seller order editing | Buyer-requested physical quantity changes and admin review exist. They require every existing item with positive quantity, preserve delivery charge and do not add another product/variant. Replacement flow can omit existing items but changes the order ID and accepts existing order-item IDs only. Seller-initiated editing is absent. | Our `order_reductions.py:72,122-134,208,669-678`; `order_revisions.py:32-35,95-109,153`; reference admin and vendor `Order/OrderEditController.php` add/remove/variant-price/generate methods and corresponding routes. |
| F03 | Counter/POS workflows | Cash sales exist. No equivalent held-cart switching/resumption or non-cash POS payment selection was found. Normal online checkout and wallet purchase do not supply these POS workflows. | Our `apps/marketplace/pos.py:26,102`; `frontend/components/marketplace/POSClient.tsx:21,34-35`; reference admin `POS/CartController.php:325-352`, `POS/POSOrderController.php:97-111,265`; reference POS cart view offers cash/card/wallet. Card recording there is not evidence of an integrated card terminal. |
| F04 | AI editorial and section tools | Product-copy generation, product-image generation and shopping history exist. Image generation is different from analyzing an uploaded image. Equivalent blog title/body/SEO/title-suggestion/image-analysis tools and product pricing/variation/general-setup tools were not found. Current quotas cover product copy, images and shopping, not those additional sections. | Our `apps/marketplace/ai.py:97-159`, `ai_images.py`, `ai_history.py:50-68`, `urls.py:470-471`; reference `Modules/AI/routes/admin/routes.php:24-31,46-51` and vendor routes `21-28`. |
| F05 | Bulk catalogue import | CSV import handles simple-product fields with validation/idempotency. Its column contract cannot import initial warehouse stock, thumbnails/images, brands or product tax selections. Reference bulk import includes current stock, thumbnail, brand and tax IDs using a spreadsheet reader. Both reference and our current import initialize simple products; complex variant import is not asserted as a reference feature. | Our `apps/marketplace/bulk.py:24-56,58,230`; reference `app/Services/ProductService.php:706-800`, especially `brand_id`, `tax_ids`, `current_stock`, `thumbnail`. |
| F06 | Report/export coverage | Commerce reports offer sales/products/stock/earnings/expenses/wishlist/tax/customers in JSON/CSV. Equivalent dedicated wallet/bonus, loyalty and refund-transaction reports plus reference PDF/spreadsheet export workflows are not supplied by this endpoint. Existing invoice PDFs and resource lists do not establish report parity. | Our `apps/marketplace/reports.py:18-35`; reference `routes/admin/routes.php:370-387,450-500`, vendor report routes; existing separate finance endpoints were not treated as absent. |
| F07 | Product-specific/system tax setup | Named taxes, inclusion/payer behavior, location selection and snapshots exist, but pricing resolves taxes from the catalogue category. No equivalent per-product tax-ID assignment or full order-wise/product-wise system-tax configuration was found. Products in one category cannot independently select different tax sets through this policy. | Our `apps/marketplace/tax_models.py:9-34`, `apps/carts/services/pricing.py:238-241`; reference `ProductAddRequest.php:108-110`, `ProductService.php:770`, `Modules/TaxModule/.../SystemTaxVatSetupController.php:66-111`. |

## Known limits and acceptance pending

- Alternate checkout currencies require online payment and two-decimal currency
  records (`apps/checkout/services/currency.py:15-23`). Wallet/COD stay in the
  base currency. Do not advertise unrestricted multi-currency payment support.
- Paymob and senangPay inherit dashboard-required refunds from
  `apps/payments/providers/regional.py:88-89`; automatic refund support across
  every gateway must not be claimed. Merchant-dashboard reconciliation needs
  acceptance, including any manual completion path.
- Razorpay is available for ordinary payments but excluded from the hosted-only
  top-up/extra-charge selection (`apps/marketplace/funding.py:17-32`).
- Live gateway captures/refunds, carrier rates/labels/returns/tracking, email,
  social login, web push, AI, ERP, analytics, worker scheduling and complete
  customer/seller/admin browser journeys still need configured-account acceptance.
- PostgreSQL instructions remain in both READMEs, and `docs/MYSQL.md` still
  describes a removed SQLite importer/rollback. Correct the buyer documentation
  together with R02. Runtime MySQL enforcement and staging/CI MySQL configuration
  are present; obsolete prose is not evidence that PostgreSQL still works.

## Optional modules

- Auction bidding, fees, winners and settlements are unimplemented.
- Full tenant-domain website Builder is unimplemented; homepage/theme editing
  is a different capability.
- The archive enables these names in `modules_statuses.json` but contains zero
  entries under either `Modules/Auction/` or `Modules/Builder/`. Full behavior
  cannot be verified against missing module source.

## Existing work preserved

The inspected source includes guest checkout/billing, review replies,
newsletter confirmation/campaigns, wallet/referrals/bonuses, named taxes,
customer-targeted and shipping coupons, digital metadata/guest download OTP,
editorial drafts/translations, ERP queues, activity/history, delivery profiles,
delivery verification, payment receipts/refund splits and order-change history.
Those implementations are not being relisted as missing wholesale. Their
presence is also not proof of end-to-end acceptance.

The frontend Dockerfile's standalone copy is supported by
`npm run build` invoking `scripts/prepare-standalone.mjs`, which copies public
and static assets. A missing-assets Docker defect was not established.

Only this report and the unfinished-work tracker were changed by the audit.
