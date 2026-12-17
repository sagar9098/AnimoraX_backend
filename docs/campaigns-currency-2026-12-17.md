# Targeted campaigns and currency conversion

## Admin pages

- `/admin/customer-campaigns`: reusable customer segments, recipient preview, individual customer search, multi-channel campaign scheduling and link to existing campaign management/pause tools.
- `/admin/currency-conversion`: global conversion switch, manual/JSON, free Frankfurter API, paid-provider bridge configuration, immediate sync, last successful update/error and currency activation controls.

## Audience and delivery rules

Customer segment filters: purchased product category slugs, historical order cities, minimum/maximum lifetime spend in the current store base currency, inactive days and joined-within days. Filters in one segment combine with AND; multiple selected segments combine with OR. Individual customer selections further restrict that audience. Inactive/deleted accounts are excluded; inactive segments never broaden targeting. Audience membership is evaluated when a scheduled batch runs. Refunded/cancelled/payment-pending/failed orders are excluded from purchase/spend targeting. Purchase-category targeting uses the current product category, not a historical category snapshot.

Multi-channel creation is one transaction: push, in-app, WhatsApp, SMS and email can be chosen together. Each delivery channel has its own broadcast record and existing recipient deduplication constraint. Use the existing campaign page to pause records. Paused campaigns are checked again before queued notification delivery. Notifications already accepted by an external provider cannot be recalled.

Campaign notification categories map to the existing customer preference matrix: orders, price drops, back in stock, recommendations, feedback/reviews, support and general. These stable preference categories are separate from arbitrary audience segments. Segments are private admin targeting data; they are not exposed as customer profiles or interests. The mobile inbox now shows the mapped category label, and each channel's existing customer preferences remain authoritative. Recommendations require opt-in by default. Scheduled campaigns do not create automatic price-drop monitoring or recurring recommendation generation.

Existing FCM HTTP v1, in-app inbox, SMTP, SMS and WhatsApp bridge delivery are reused. Provider setup remains server-side; the app does not receive service-account or provider credentials. Native Firebase setup is still required as described in `app/FIREBASE_NOTIFICATION_SETUP.md`. Direct live WhatsApp/FCM delivery cannot be certified without those accounts/configuration.

## Exchange rates

Rate direction is always `1 store-base unit × rate = quote-currency amount`. Manual JSON example:

```json
{"base":"USD","rates":{"USD":1,"EUR":0.92,"INR":91.96}}
```

Use the actual store base. Validation rejects nonfinite, nonpositive, out-of-range rates, wrong base and invalid currency-code formats. Imports run atomically. Existing visibility, checkout permissions and precision are preserved. Newly imported/fetched currencies start inactive; enable reviewed currencies explicitly. Manual corrections can also use the existing Currencies business tool. The base currency's rate must remain 1.

Free mode uses `https://api.frankfurter.dev/v2/rates` without a key. It refreshes configured currency pairs; an empty configuration starts with USD/EUR/GBP/INR targets excluding the base. Add other currencies manually before automatic refresh. The underlying reference rates have their own publication cadence, not live-trading prices. Live provider format was checked with public USD/EUR/INR data (HTTP 200); no customer data is sent.

Paid mode expects an HTTPS provider bridge accepting `?base=USD`, a Bearer token supplied by a server environment variable, and a response shaped like the JSON example (optional `date`). It is provider-neutral, not a claimed direct integration with every paid service. The configured URL is protected by existing public-DNS-pinned HTTPS/no-redirect egress controls; responses are bounded, secrets never returned to the UI and errors sanitized.

Automatic checks use a database lock and two-hour attempt interval; failed attempts retain last good rates. Manual Sync now is rate-limited to one attempt per minute. A configuration/base change during an outbound request prevents stale results being applied. Disabling conversion stops automatic requests, hides available public display rates and blocks new alternate-currency checkout quotes. Already created orders/quotes and historical financial records retain their snapshots.

The website's existing currency switcher/display-money hook uses these rates. This change does not implement a separate native-app currency selector; app checkout continues to use the server's quote currency.

## Deployment

Apply `marketplace.0044_campaign_segments_currency_sync` and restart backend workers. This migration was applied to the local QA/test databases only.

Run `python manage.py run_scheduled_jobs` periodically (for example every 5 minutes using your hosting scheduler). The command now includes due currency refresh and notification delivery; the currency sync itself enforces the two-hour interval. A running external scheduler is required—saving settings does not start a background process inside web requests. Standalone currency refresh is `python manage.py sync_currency_rates`.

The app remains local, as previously requested. No commit/push or production provider sending was performed for this work.

## Verification evidence

- Focused backend validation/integration tests cover filters, audience deduplication, preferences, import atomicity, sync interval, provider failure retention, permissions, disabled conversion and multi-channel campaign creation.
- Frontend component tests cover switch persistence, invalid JSON rejection and default push/in-app atomic submission.
- Local signed QA browser journey creates a synthetic segment and a year-2099 campaign, checks the currency toggle, then pauses the synthetic campaigns/segments and restores original conversion settings. Both pages were checked at 390/768/1440 pixels with no horizontal overflow or page exceptions.
- Browser artifacts: `tmp/campaign-currency-qa/result.json` and screenshots. Synthetic QA helper: `app/scripts/check_campaign_currency_admin.mjs`. No real recipient was messaged.
- Final verification: backend 32 tests passed; frontend 3 component tests passed; Next.js production build passed; scoped ESLint/Ruff and diff whitespace checks passed. Migration drift/system checks passed. Flutter 21 tests passed and 1 skipped; analyzer has no errors/warnings but reports 3 existing Firebase API deprecation infos (therefore exits nonzero). Native provider delivery remains unverified.

Reference: [Frankfurter API documentation](https://frankfurter.dev/).
