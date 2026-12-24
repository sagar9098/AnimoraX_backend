# AnimoraX 1.1.1 — Update Notes

## Selected-product coupon codes - 22 December 2026

- Admin and seller coupon forms support All eligible products or Selected products, with a searchable multi-product selector. All variants of a selected product qualify.
- Mixed-cart percentage/fixed discounts, caps and minimum purchase use eligible items after item promotions. Seller restrictions still apply; cross-seller targets and selected-product shipping coupons are rejected.
- Invalid coupon application is validated before saving. Removing the last selected product clears that coupon when the cart is read. Existing unrestricted coupons preserve their behavior. Order pricing snapshots include the selected-product scope and targets.
- Requires promotions.0007_coupon_selected_products; applied to local development. Customer website and app receive the server-calculated discounts through their existing cart/checkout APIs.
- Verified: 13 regression cases in a temporary isolated MySQL database, 14 frontend resource/form checks, TypeScript, scoped lint and Django system/migration checks. The old reused test database had a historical duplicate-column migration mismatch; development/demo records were not repaired or reset.

## Admin Hub theme - 22 December 2026

- Added Admin Hub as a selectable built-in preset: rounded sculpted cards, neutral surfaces and pill controls inspired by the supplied dashboard reference.
- Light mode uses orange accents; dark mode uses purple accents. Admin-specific styling is scoped to the selected preset. Existing assignments/defaults remain unchanged.
- Migration themes.0006_seed_admin_hub adds the published preset. Select Admin Hub in Admin > Themes and publish to the Admin panel scope to activate it.
- Verified: nine semantic/normal-text contrast checks, three frontend theme-runtime tests, CSS parsing, Ruff, Django system and migration checks. Migration applied successfully to the configured local development database. Authenticated browser appearance has not been verified.

## Native shipping and provider validation - 21 December 2026

- Added separate native Shiprocket, EasyPost, Shippo, Easyship, DHL Express and Australia Post options in administration; existing HTTP bridge configurations remain available. These six adapters do not mean all 13 carrier integrations are native-complete.
- Shiprocket supports domestic India forward/COD. EasyPost and Shippo add postage purchase/refund and configured return-service support. Easyship uses API 2024-09. DHL uses the supplied official REST 3.4.1 schema. Australia Post adds domestic AUD account pricing, manifestation, labels and tracking. Documented unsupported operations remain explicit errors rather than false success.
- Durable booking progress prevents blind duplicate paid-label purchases and cross-carrier fallback after uncertain external side effects. Return pickups have a separate booking journal; requires returns migration 0004.
- Added Paymob refund submission/callback handling and strict shipping/notification provider acknowledgements.
- Verified with 113 mocked adapter/contract tests, Django system/migration checks, frontend TypeScript/scoped ESLint and an isolated-output Next.js production build. These are not live-provider acceptance tests. No production data or live bookings/payments were changed. Remaining native carriers and limitations are recorded in backend/docs/integration-verification-2026-12-21.md.


## Dynamic billing tax identifiers and invoices - 21 December 2026

- Manage billing tax-number types in Payments & rewards > Tax definitions, with names/codes, countries, number formats and length limits. Enable/disable types while preserving historical data.
- Customer and seller website billing forms use the same registry. Removed duplicate identifier controls and stale identifier writes from Store settings.
- Checkout freezes company, tax-type label and tax number; PDFs print the saved identity with legacy GSTIN support. Format validation does not verify government registration or guarantee tax credit.
- Required migrations: accounts.0017 and marketplace.0049. Render startup runs pending migrations before Gunicorn.
- Verified: production Next.js build (isolated output directory), 5 targeted web tests, 5 isolated backend tests, scoped lint, backend system check and migration consistency. Full DB-backed billing suite remains unverified; database setup did not complete.
- Flutter changes remain local and are excluded from these commits.


## Customer billing tax controls - 21 December 2026

- Added administrator controls to enable GSTIN and/or VAT in Business settings. Customers only see enabled types; arbitrary “Other tax ID” entries are no longer accepted.
- Backend validates the selected type, GSTIN structure and India country code, or VAT country prefix and basic identifier format. This is format validation, not confirmation against a tax authority registry.
- Requires backend migrations `accounts.0016` and `marketplace.0048`.
- Verification: backend Ruff and migration consistency checks passed; frontend typecheck and 7 focused Vitest tests passed. Local database tests could not finish because the configured test database was unavailable. Production build was blocked by a lock on `.next/standalone`.

## Campaign lifecycle and review fixes - 18 December 2026

- Preserve pending messages while campaigns are paused and add administrator resume/retry controls. Retry transient failures with backoff and maximum attempts; configuration failures remain visible.
- Separate queue completion from delivery completion, show per-status delivery counts, add rejection reasons visible to sellers, and serialize seller edits against admin approval.
- Validate SMS/WhatsApp content limits before scheduling. Requires engagement migration 0010 and marketplace migration 0047 plus worker restart. Licensing remains enabled.
- Verification: 76 focused backend tests, 11 frontend tests, typecheck, lint, system/migration checks and production build passed. See `docs/campaign-lifecycle-fixes-2026-12-18.md` for scope and limitations.

## Campaign API format-suffix and notification regression fixes - 18 December 2026

- Fixed custom segment and seller campaign actions receiving DRF `.json` format arguments, including missing-segment preview returning 404 instead of 500. Related campaign write actions accept format suffixes too.
- Updated the legacy dispatch regression to exercise administrator-enabled Firebase/FCM with a registered test device and validated payload/receipt. Push disabled by the administrator remains blocked and is explicitly tested.
- Signed-licence targeted batch: 19 passed; route audit: 4246 requests over 1046 registered routes with zero server errors. Licensing source/settings remain unchanged. Details: `docs/dispatch-format-fixes-2026-12-18.md`.

## Seller campaigns and notification controls - 18 December 2026

- Added seller-owned campaign requests with purchase-category/city filters, eligible customer selection, pagination, pending-request editing and pause controls. Shared-provider delivery requires unrestricted admin approval; cross-store targeting and seller self-approval are blocked.
- Added seller notification preferences, private inbox and push controls under `/seller/notifications`; channel/category choices persist on the backend.
- Seller finance currencies now use active administrator-configured rates. Disabled conversion is enforced server-side for alternate-currency reports; existing transaction currencies remain preserved.
- Requires marketplace migration 0046. Provider credentials and global rates remain admin-owned. Production build, 9 UI tests, backend regression and local seller checks at 390/768/1440 px passed. No real messages were sent. Details: `docs/seller-campaigns-2026-12-18.md`.

## Targeted campaigns and currency controls - 17 December 2026

- Added reusable filter-based customer segments, individual-customer search, recipient previews and atomic multi-channel campaign scheduling for push, in-app, WhatsApp, SMS and email. Existing notification opt-outs and server-side provider configuration remain enforced.
- Added a dedicated Currency Conversion admin page with manual JSON import, free Frankfurter rate sync, paid-provider bridge configuration, enable/disable controls and rate availability/status management. Scheduled worker checks automatic rates every two hours; old rates survive provider failure.
- Added campaign categories to mobile inbox records. Audience segments remain private admin targeting rules, distinct from notification preference categories.
- Deployment and verification scope: `docs/campaigns-currency-2026-12-17.md`. Requires marketplace migration 0044 and a scheduled worker. Native Firebase/WhatsApp delivery remains dependent on external provider setup. Native currency-selector UI is not included in this change.

## Customer account, billing and notification updates - 16 December 2026

- Added optional customer business name, tax country, GSTIN/VAT/other tax ID with format validation. Checkout snapshots these details for future invoices; existing invoice identity is retained after profile edits.
- Replaced web customer self-deletion with a separate email-only account closure request page. Direct customer deletion API calls are denied.
- Added a super-admin customer archive action with a required reason. Retains original profile and financial/audit references, disables the historical account and releases its email/phone for a separate verified signup. Existing order/refund/wallet closure restrictions remain enforced. Disable/Enable remains a separate reversible action.
- Added backend notification preferences for push, in-app, SMS, email and WhatsApp, with category choices for orders, price drops, restocks, recommendations, review reminders, support and other updates. Preferences are checked before queueing and delivery; disabled queued deliveries are skipped.
- Added admin template category controls and a WhatsApp channel using a configurable server-side provider bridge. Provider accounts, credentials and configuration remain required.
- Added independent customer/seller mobile theme scopes and admin mobile color editing. These prepare backend/admin support; the Flutter app is separate work in progress and is not included in this web release push.
- Deployment requires the new accounts, engagement and themes migrations. Notification and archival migrations have not been applied during this implementation. Native Firebase configuration and real push delivery remain pending; price monitoring/recommendation scheduling is not created by preference switches alone.
- Verification scope: the earlier billing-profile work had focused local checks; subsequent notification preferences, archival and latest UI work were not tested or built, per request. This section records implementation, not production verification.

Release notes updated: 11 December 2026 (verification scope is recorded below)
Release type: Web performance, navigation reliability, seasonal effects and gift campaigns

## Translation integration and loading

- Connected admin, seller and customer static UI text to local dictionaries, including business-tool tabs, tables, forms, status badges and validation. Kept panel preferences separate from storefront language.
- Imported the completed 36-language exports into the existing runtime dictionaries. No external translation service runs in the website.
- Added selected-language import caching, lazy Hindi messages and atomic panel language changes. Browser verification found zero foreign dictionary requests on English start and zero additional requests when returning to a previously loaded language.
- Runtime loading details and limits: `frontend/docs/locale-loading-implementation.md`.
- Verification and exact coverage: `frontend/docs/ui-translations-2026-12-15.md` and `frontend/docs/ui-translation-coverage.json`.

## PageSpeed follow-up - 15 December 2026

- Added responsive WebP sizes for public cards and shared artwork, retaining originals and native fallback.
- Fixed standalone Sharp native dependency packaging; verified actual thumbnail bytes rather than just generated URLs.
- Replaced shimmer background-position animation with transform-only card highlights and static hero placeholders.
- Restricted storefront interaction transitions to transform/opacity.
- Added optional guest-session lookup to avoid an expected 401 console request; protected profile API behavior remains intact.
- Verification: 27 focused tests, typecheck, scoped lint and production build passed. Local browser navigation succeeded with no failing requests; one 384px WebP sample was 6,636 bytes versus a 26,564-byte original (about 75% smaller).
- Live post-deploy PageSpeed scores and real-user metrics remain unverified. See frontend/docs/pagespeed-fixes-2026-12-15.md for scope and evidence.

## Loading, refresh and image updates - 11 December 2026

### Rate limits and repeated refreshes

- Removed the overlapping anonymous/user throttle: guests now consume only the anonymous endpoint budget. Authenticated read budgets are separated by view/action; normal writes retain a shared budget.
- Separated shared token-bucket read budgets by resolved route template. Changing object IDs or query filters does not create a fresh budget. Write requests continue to share an identity budget.
- Exempted clean, anonymously accessible published product, review and storefront images from both endpoint throttles and the shared token bucket. Public branding logo reads are also exempt.
- Preserved private-file permissions, private/paid download throttles, upload limits and other scoped protection. Unpublished, quarantined and non-image files are not treated as public-image exemptions.
- Default frontend queries no longer automatically retry 429, 503, 504 or selected non-retryable client errors, reducing repeated requests during failures. Explicit per-query retry settings remain independently configured.
- Aligned normal API deadlines: 30-second upstream proxy reads and a 35-second browser API timeout. Longer upload/database/download deadlines remain separate. Longer deadlines improve tolerance; they do not make the backend faster.

### Image feedback and product navigation

- Added lightweight theme-aware CSS shimmer to product/category images and shared public hero imagery, without an extra library.
- Fixed homepage card backgrounds overriding the shimmer by rendering a separate non-interactive loading layer. Loading clears on success/error and cached images settle immediately. Reduced-motion uses a static placeholder; seasonal decorative artwork opts out.
- Added a product-route loading boundary so navigation can display a skeleton while destination data streams.
- Reused server-loaded product data in the detail query and deduplicated product lookups within a server render. Product thumbnails use low fetch priority to reduce competition with navigation.
- Image loading does not intentionally disable product links. The exact reported slow-image click scenario has not yet been verified end to end in a production browser.

### Server concurrency and public-data caching

- Render startup defaults to one Gunicorn gthread worker with four threads; `WEB_CONCURRENCY` and `GUNICORN_THREADS` can override these values. The Docker command also defaults to one worker/four threads. This bounds default concurrency without multiplying worker memory.
- Added cookie-free 30-second Next.js caching for public branding and enabled-language settings, with a two-second cold-fetch deadline and safe default fallback. Cached revalidation can retain the prior successful response; a genuinely cold cache still needs a successful fetch.
- Cached public redirect lookups for 30 seconds and reduced the cold lookup deadline to one second. Redirect targets remain validated site-local paths. Redirect edits can take up to the cache interval to appear.
- Added generation-scoped stale snapshots for selected public configuration/content policies during cache-refresh contention, retained for the normal TTL plus 60 seconds. Administrative generation invalidation also invalidates the corresponding stale key.
- Stale fallback excludes private data, product prices/stock, homepage schedules and offers. Cart, checkout and permission checks remain fresh. It is a bounded fallback for cache refresh contention, not a general offline mode.

### Verification and rollout status

- Refresh/image protection: 40 focused checks passed for the public-image exemption; shared read-budget isolation subsequently passed 38 checks.
- Shimmer: 8 focused tests, typecheck and lint passed. An isolated browser CSS check confirmed that the shimmer survives homepage background rules and does not intercept clicks.
- Product navigation: 8 focused tests, typecheck, scoped lint and production build passed. Production slow-image navigation reproduction remains pending.
- Latest four loading optimizations: 20 frontend tests, 5 backend tests, typecheck, scoped lint and production build passed.
- These are separate overlapping check runs, not an additive count of unique tests. Render concurrency changes have not been load-tested on the deployed instance.
- Code was pushed to both repositories. Deployment completion and before/after production performance remain unverified; these notes do not claim that all 429/504 responses or hosting cold starts are eliminated.
- Before the latest optimizations, individual live samples measured homepage first response at 9.6 seconds, complete HTML download at 13.4 seconds, frontend-proxied homepage API at 2.7 seconds, direct homepage API at 7.4 seconds and direct branding API at 12.6 seconds. These sequential samples are not a controlled benchmark or Core Web Vitals result.
- Deploy both services, confirm the active Gunicorn startup command and environment overrides, then compare cold/warm homepage and navigation timings. Public settings/redirect changes may take 30 seconds to propagate.

## Homepage performance improvements

**Status: Application fixes implemented and pushed; latest production deployment and performance verification pending.**

The homepage previously waited for browser JavaScript and a slow homepage-data request before displaying its hero and product sections. Repeated stock calculations also made homepage data generation expensive.

Version 1.1.1 includes:

- Batched inventory loading instead of separate stock queries for every homepage product card.
- Server-preloaded homepage sections, allowing hero and product content to arrive in the server-rendered page.
- Separate mobile homepage queries and session-aware audience selection.
- Concurrent language and branding loading, plus a timeout for server API reads.
- Removal of unnecessary trailing-slash redirects from API requests and product-image downloads.
- Deferred image loading for inactive hero slides.
- Removal of four unused static logo images superseded by dynamic branding, reducing packaged frontend assets by approximately 3.8 MB.

## Navigation and scrolling fixes

**Status: Targeted fixes implemented and verified in the checks below.**

- Removed homepage wheel interception, forced section jumps and the scrolling cooldown. Mouse, trackpad, touch and keyboard scrolling use the browser's native behaviour.
- Retained smooth anchor scrolling, added a sticky-header offset, and preserved reduced-motion preferences.
- Replaced paused, transparent off-screen entrance animations with intersection-triggered animation. Content stays visible while waiting; removed nodes are released and animation staggering is bounded.
- Added a route loading boundary so shared navigation remains available while a destination is loading.
- Added request cancellation and bounded waits for upstream API reads, profile lookup and session refresh. Uploads, downloads and database operations retain longer time allowances.
- Return retryable timeout/service responses without clearing valid session cookies during temporary upstream failures.

The local production-build browser checks completed Shop, Offers and Stores navigation without a document refresh. This is scoped verification, not a claim that every intermittent production freeze has been reproduced or eliminated. The first Shop transition still took approximately **11.6 seconds** in the latest read-only API-bridge run; variable API/navigation latency remains an observation to investigate separately.

## New Year celebration

- Added a separate **Admin > Effects > New Year** switch, priority and desktop/mobile schedule controls.
- Added a generated, optimised gift-and-fireworks hero. The heading defaults to 2027 and all copy, artwork and links remain editable.
- Added animated background fireworks with configurable desktop/mobile counts, cycle, radius and opacity. Fireworks and confetti follow the theme accent by default; custom colour is optional.
- Shoppers can pause celebrations. Hidden tabs pause the animation, reduced-motion disables it, and decorations do not intercept clicks or scrolling.
- Gift campaign pages can supply the New Year products, real discounts and SEO. Existing Christmas and Sakura settings remain independent.
- New schema migration: `storefront.0015_new_year_effect`. New Year is disabled by default; enabling it is an administrator choice.

New Year verification: 22 focused frontend tests and 32 focused backend tests passed; frontend production build, typecheck, scoped ESLint/Ruff and migration consistency checks passed. The local production-build browser checks also passed 11 New Year checks: hero artwork, animated transforms, theme colour, pause/resume, pointer transparency, mobile counts/overflow and reduced motion. Evidence: [New Year verification](frontend/docs/verification/new-year-2026-12-10.json). These targeted checks supplement the earlier 1.1.1 verification below.

## Dynamic seasonal effects

- Added a dedicated **Admin → Storefront → Effects** section with theme-matched ON/OFF switches for Christmas and Sakura Rain.
- Added editable messages, hero copy, button labels, local link paths, artwork URLs and PNG/JPEG/WebP uploads using the configured storage provider.
- Added animation density, fall duration, size, opacity, drift and colour controls, separate mobile/desktop visibility, homepage-only mode, schedules and selectable effect priority.
- Added Christmas greeting ribbons, a seasonal hero slide, corner decorations and an optional background tree while preserving the selected storefront theme and existing homepage slides.
- Corrected corner-decoration layering above the header. Background tree artwork, size, side, opacity and mobile visibility are configurable.
- Snow uses the active theme accent by default. **Theme / Custom** colour selection is available. Theme mode also tints uploaded particle artwork through its alpha; custom mode preserves the artwork's original colours.
- Effects respect reduced motion, support shopper pause controls and pause motion in hidden tabs. Administrator, seller and support workspaces exclude the decorative layer.
- Added bounded configuration validation and ownership/scanning checks before uploaded storefront artwork becomes publicly accessible.

## Gift campaign pages and SEO

- Added **Admin → Storefront → Gift campaign pages** for page titles, URL slugs, introductions, approved product selections and publication schedules.
- Added optional percentage or fixed per-unit campaign discounts using the existing cart pricing engine. Unpublishing or deleting a campaign disables its linked promotion.
- Added configurable SEO titles, descriptions and comma-separated keywords, canonical URLs and sitemap entries for currently published campaign pages.
- Added a campaign-page selector in Christmas settings that fills the hero and ribbon destinations. Labels such as **Explore gifts** remain editable.
- Saved effect links are updated when their linked campaign slug changes; unrelated custom links are preserved.

## Latest verification — 10 December 2026

| Check | Result |
| --- | --- |
| Focused frontend tests: API proxy, admin access, API client, homepage, effects, gift SEO and theme runtime | 40 passed |
| Focused backend tests: effect settings, artwork ownership, gift discounts, cart pricing, media uploads and branding (isolated local MySQL) | 41 passed |
| TypeScript check | Passed |
| Production frontend build | Passed |
| Lint for the changed frontend and backend code | Passed |
| Guest browser navigation: Shop, Offers, Stores | Passed without document refresh |
| Native wheel scrolling | Passed: a 240px wheel input scrolled 240px without interception |
| Entrance animations and off-screen content | Passed: animations settled; off-screen content was not hidden |
| Built-in snow theme-colour binding | Passed in browser |
| Uploaded snow theme-colour rendering | Passed: rendered pixels matched two different theme accent colours |
| Reduced-motion scrolling and mobile width | Passed |
| Uncaught JavaScript errors in covered browser flows | None |

Browser checks used a local production frontend build and a read-only bridge to production APIs. Christmas visibility and particle artwork were overridden only in that local test configuration. No production settings, orders, discounts or accounts were changed. These checks cover guest navigation and the listed rendering behaviours, not every authenticated workflow or device.

Evidence: [browser checks](docs/release-1.1.1-verification-2026-12-10.json), [uploaded-artwork colour checks](docs/release-1.1.1-artwork-verification-2026-12-10.json). Configuration and artwork details: [seasonal effects guide](frontend/docs/seasonal-effects.md).

## Initial homepage-performance verification — 7 December 2026

| Check | Result |
| --- | --- |
| Backend storefront tests | 10 passed |
| Focused frontend tests | 16 passed |
| TypeScript check | Passed |
| Production frontend build | Passed |
| Backend lint and formatting | Passed |
| Frontend lint | No errors; five existing warnings |
| Homepage stock query budget | Four queries per product section in both one-product and seven-product regression cases |

Live checks after the push confirmed hero and product content in the server HTML. A sampled homepage-data response took approximately **1.50 seconds**, compared with the earlier **11.49-second** first-request sample. These are individual HTTP measurements, not a guaranteed load time or a browser Core Web Vitals score.

## Production demo media restored — 7 December 2026

- Restored all 71 product photos through the local frontend connected to the production API.
- Verified public delivery of all 71 images using the configured Cloudinary storage.
- Restored and verified the digital planner download, including ZIP integrity.
- Preserved product IDs, prices, inventory quantities and seller ownership.

Cloudinary configuration and restored demo records are deployment data; buyers must configure their own media storage. This update does not include production credentials.

## WhatsApp Cloud API adapter — 17 December 2026

- Added Admin > SMS setup with Twilio and HTTPS bridge options, encrypted credentials, enable/disable, account verification and consented test SMS. Customer campaigns links both SMS and WhatsApp provider setup.
- Paid currency provider tokens can now be saved encrypted from the currency admin page; manual/JSON, free API, on/off and two-hour worker-driven refresh remain available. Individual rate editing is linked from the page.
- New migrations: engagement.0009_smssettings and marketplace.0045_currencyconversionsettings_encrypted_token. No live SMS/WhatsApp delivery was claimed or tested without provider credentials.

- Added Admin > WhatsApp setup: encrypted token storage, enable/disable, approved template/category mappings, connection verification and consent-gated test sending. No WhatsApp environment changes are required through this form. Existing tokens are preserved unless replaced.
- Requires `engagement.0008_whatsappsettings` migration; scheduled campaigns still require the hosting worker. Frontend production build and setup component tests passed.

- Added official Meta template-message delivery alongside the existing custom bridge, with server-only credentials, category-specific template mappings, country-code phone validation and provider message IDs.
- Campaign opt-outs and pause checks remain enforced. API acceptance is not a delivery/read receipt; webhook tracking is not included.
- Setup: `docs/whatsapp-cloud-api.md`. Configure hosting variables and approved templates before sending. No real message has been sent during local verification.
- Focused WhatsApp/campaign tests: 15 passed. Broader engagement suite: 6 checkout-fixture setup errors (403); those tests are not verified by this change.

## Applying the update

1. Back up the existing deployment and database.
2. Deploy the updated backend and frontend together.
3. Apply backend migrations with `python manage.py migrate`. This includes the new accounts, engagement and marketplace migrations, along with `common.0006_storefront_artwork` and storefront migrations through `0015_new_year_effect`.
4. Rebuild the frontend using `npm ci` followed by `npm run build`.
5. Restart the application services using the existing deployment procedure.
6. Verify homepage navigation, scrolling, theme changes, product images and signed-in customer/seller views.
7. Configure effects and publish gift pages as required. In Christmas or New Year settings, select the published campaign and save its button labels and destinations.

The initial homepage-performance changes did not require schema changes. The complete 1.1.1 feature set adds effect configuration, storefront-artwork support and gift campaign records, so the migration step is required.

Render Free idle cold starts remain a hosting limitation. Uploaded media should use configured persistent storage such as Cloudinary, S3, or a persistent server disk. Native Android/iOS apps are not included in this web update.

## Orbit Desk admin theme - 22 December 2026

- Added Orbit Desk as a separate light/dark built-in preset with editable theme colours, floating glass navigation, rounded panels and locally hosted Urbanist (27.8 KB). Existing theme assignments are preserved.
- Admin styling is scoped to Orbit Desk; existing business routes, actions and API contracts are retained. No external demo scripts or business data are imported.
- Verified: 18 backend semantic/contrast checks, 3 theme runtime tests, TypeScript, CSS parsing and local migration. Actual-CSS layout fixtures had no horizontal overflow at 500/768/1440 in both modes. Authenticated admin workflows and production deployment remain unverified.
- Deployment requires themes.0007_seed_orbit_desk. Select the Orbit Desk preset in admin theme management and assign it to Admin panel to activate it.

## Orbit Desk admin-only scope - 22 December 2026

- Renamed the preset, slug, CSS selectors/file, migration, tests and documentation to Orbit Desk (orbit-desk). Admin-only scope is enforced by backend publishing and assignment validation, with non-admin resolution protection. The gallery filters by publish target and mobile builders exclude this preset; inherited draft restrictions are retained.
- Local unpublished preset and migration record renamed without deleting theme IDs or assignments. 17 focused theme/scope tests passed, including seven rejected non-admin scopes and a valid admin assignment. TypeScript and CSS parsing passed. Authenticated UI flows remain unverified.

## Multiple selling platforms - 22 December 2026

- Author console links to selling-platform management and confirmed-sale licence issuance. Issued codes bind product/platform/buyer email and use existing activation protections. Added active-platform discovery and website activation selector; legacy Envato remains the default verified route.
- Nine isolated licence tests, Django checks/migration consistency and frontend TypeScript/scoped lint passed. Requires license-server licensing.0004 migration; production database and external platform checkout integrations were not changed.

## Separate seller web theme - 22 December 2026

- Added seller_panel as a separate assignment/resolution target and browser cache. Seller routes no longer resolve customer_website assignments. A seller assignment takes priority over the shared global fallback.
- Orbit Desk now supports admin_panel and seller_panel, while remaining unavailable to customer website and native-app targets. Seller layout imports its full workspace CSS; admin theme gallery and web draft builder expose Seller web panel.
- New file: backend/apps/themes/migrations/0008_alter_themeassignment_scope.py. Updates published Orbit Desk supported scopes without auto-changing active assignments. Applied locally; required in production before publishing to Seller web panel.
- Verification: focused backend checks, four frontend runtime tests, TypeScript and scoped lint (one existing effect-dependency warning). Authenticated seller browser visuals not exercised.

## Buyer documentation — 22 December 2026

- Refreshed the public licence-site buyer manual and offline export against current navigation, independent themes, tax identifiers, providers and deployment commands. Removed author-only licence-service setup from the public activation guide.
- Added separate Flutter customer/seller setup and branding, release signing, Play Store/App Store publishing, Firebase/FCM/APNs and release-readiness guides. Included four placeholder native Firebase JSON downloads.
- Added labelled local demo/configuration screenshots; retained older screenshots are identified as illustrative. No authenticated production business data was published.
- Documentation rendering, internal links, images and responsive light/dark layouts are checked separately from deployment/provider acceptance. No production deployment, signing-key generation, store upload or live Firebase delivery is asserted.

## Gumroad purchase verification ? 23 December 2026

Official Gumroad licence verification is integrated in the independent licence service, with per-product Gumroad IDs, platform/key/email matching, refund/subscription rejection and periodic online rechecks. The marketplace activation input accepts native Gumroad keys only for its platform; Envato and author-issued UUID formats remain supported. Admin activation shows Gumroad-specific instructions. Live purchase acceptance requires operator configuration and a genuine licence key; deployment is separate from local tests.

## Licence expiry ? 23 December 2026

Added optional product validity days and individual licence expiry, separate from support expiry. Gumroad subscription end dates and author dates use the earlier effective limit. Signed token online/offline validity and marketplace licence caching respect expiry. Author purchase records, issued-code summary/email and web licence status display the date. Existing lifetime licences remain unchanged; migration/deployment is required.

## Expiry reminder emails ? 23 December 2026

Added automatic licence expiry reminders for 30/25/20/15/10/5/1/0 days remaining, with private delivery history, duplicate protection and renewal-aware scheduling. The independent licence service needs SMTP plus the hourly scheduled command; no production mail was sent by local tests.

## Domain licence plans - 23 December 2026

Licence-server purchases support 1/3/10 domain plans; CodeCanyon always remains single-domain. At capacity a new production activation deactivates the oldest, retaining records for audit. Same-domain reinstall replaces its old installation. Token validation rejects a different domain/installation and inactive records. Active buyer backends check online at intervals capped at five minutes, clear tokens on definitive rejection, and retain existing signed grace during outages. This controls installations, not customer/seller login devices. Deploy both services and apply licence-server migration 0009; the backend needs no schema migration. Author Console forms show plan selection and active usage; full DB backup/restore retains plans.

## Optional release downloads

Release URL and package hash can be omitted for marketplace-delivered updates. Version/release notes remain visible; direct download is hidden when no link is supplied. Requires licence-server migration 0010 and backend installation migration 0003 plus frontend deployment.

## Release version alignment

Installed backend version is shipped in config/version.py as 1.1.1, independent of environment variables. Future release code updates its version automatically; buyers do not edit .env. Existing APP_VERSION environment values are ignored.
## Calculation fixes - 24 December 2026

Fixed cent allocation for merchandise/shipping coupons across multiple lines or sellers; partial-return rounding and remaining-item return eligibility; and cumulative processed-refund classification. Final targeted calculation/commerce suite passed 135 tests. See calculation-audit-2026-12-24.md for exact coverage and limits. No migration required; distribution copies were not refreshed by this audit.

## Direct carrier APIs and encrypted shipping setup - 24 December 2026

Added direct Delhivery B2C, Sendcloud v3, Royal Mail Click & Drop OBA, Canada Post contract REST and USPS OAuth/Payments/Labels/Tracking adapters alongside the existing six native integrations. Native creation journals preserve carrier references and prevent blind duplicate label purchases. Carrier-specific encrypted credentials and safe settings/status metadata are shared with independent seller accounts; blank values preserve saved secrets. Legacy connectors remain compatible but are absent from new carrier setup. DTDC/XpressBees require merchant specifications. See NATIVE_CARRIERS.md for portal-only steps and capability limits. Apply shipping.0011 and preserve SECRET_KEY when restoring/moving databases. Live carrier purchases/refunds were not performed.

## Shipping provider duplicate-code fix - 24 December 2026

Case-insensitive carrier code conflicts now produce an actionable field error, including concurrent creation. Admin setup offers explicit editing of an existing provider while preserving entered credentials and saved advanced configuration. Successful creation switches the form to editing so subsequent saves update the same provider. Exact-code lookup covers providers outside the loaded page.
