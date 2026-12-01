# Remaining reference comparison — 2026-12-01

Scope: web storefront, seller panel and admin; mobile apps excluded. This updates
the original 23-area database audit using the implementation status and current
source. It is not a complete runtime acceptance test or a percentage parity score.

## Remaining work: eight grouped areas

| Area | What remains |
| --- | --- |
| Paid order changes | Current flow fully refunds then creates a separately payable replacement. Editing the original paid order with only the extra charge or partial difference refund is absent. |
| Taxes and coupons | Tax-payer configuration, shipping/free-delivery coupon types and complete discount-funding reconciliation across refunds. Named inclusive/exclusive taxes and targeted coupons already exist. |
| Currency checkout | Currency conversion currently changes displayed prices; checkout/payment stay in the base currency. |
| Editorial/blog | Click counters, scheduled translated drafts, granular crawler controls and category publication filtering. Basic drafts, translations and revision history exist. |
| Digital catalogue administration | Full delegated-admin editing of seller digital metadata and after-sale files. Seller editing and guest OTP downloads exist. |
| Customer/staff interfaces | Complete web screens for activity/recommendations, delivery location/emergency contacts and AI conversation history. Several backing APIs exist. |
| AI conversations | Multi-turn context in shopping prompts. Queued product-image generation exists; it requires a configured worker and provider. |
| Email marketing | Newsletter campaign delivery and structured social/page-link visibility settings. Subscription confirmation/unsubscribe and basic branded templates exist. |

## Two optional modules absent

- Auction bidding, entry fees, winners and associated settlements.
- Full tenant-domain website Builder. Configurable homepage sections/themes exist.

The supplied archive has schema/config references for these modules but lacks
their full module source. They should not be represented as verified core features.

## Acceptance work, separate from missing functionality

Real merchant payments/refunds, carrier rates/labels, outbound email, AI, ERP and
analytics require configured accounts and acceptance tests. Adapter/model presence
does not establish successful live integration. Complete visual acceptance of new
journeys also remains outstanding.

Core products, cart, checkout, payments, orders, shipping and seller/admin already
exist. Adding duplicate tables or more modules is not needed to establish that.

## Cleanup evidence

MySQL `animorax`: 69 products, 70 orders; zero pending migrations at cleanup.
SQLite databases/backups/importer removed; MySQL data and all migrations retained.
See `cleanup-20261201.json` and `GAP_IMPLEMENTATION_STATUS.md`.
