# Seller communications and currency audit — 18 December 2026

## Added

- `/seller/campaigns`: submit a single-channel campaign for admin approval, filter by
  purchased category slugs and order cities, select individual eligible customers,
  edit a pending request, list/paginate requests and pause approved delivery.
- `/seller/notifications`: authenticated user's persisted channel/category preferences,
  existing device push controls and private inbox, linked from seller navigation/header.
- Admin Customer campaigns now contains seller campaign review, explicit approve and pause.
- Seller finance currency options use active public rates instead of the static currency
  list. If conversion is disabled, alternate report conversion is rejected server-side;
  the base currency remains available. Valid configured three-letter report currencies
  are supported instead of being limited to the previous static enum.

## Isolation and ownership

Seller campaigns always use `audience=customers` and `preference_category=recommendations`.
Seller identity is assigned from the authenticated request. All new seller campaigns are
inactive and unapproved. Seller-submitted ownership/approval flags are ignored. Shared
provider settings and rates remain managed by unrestricted admins. Approval requires the
dedicated unrestricted-admin endpoint; generic broadcast serialization cannot approve a request.

Recipients are active, nondeleted customers with a noncancelled/nonrefunded/nonpending
seller order from that exact store. Filters apply to that store's orders and are rechecked
at dispatch. Other stores' customers cannot be selected. Seller campaigns cannot target
newsletter subscribers or bypass promotional preferences. Pending requests can be edited;
approved/started campaigns must be paused and recreated if their contents change.
Inactive seller accounts cannot be approved and their audiences are empty at dispatch.

Seller filters are per campaign, not reusable administrator segment records. No storewide
spend or activity data is exposed to sellers. Provider credentials, Meta templates and SMS
sender registration remain administrator-managed; seller delivery uses the same provider
configuration. A hosting worker must run scheduled jobs. No real messages were sent.

Apply marketplace migration 0046 together with earlier pending migrations and restart
backend/workers before using these pages. Existing admin campaigns default to approved,
preserving their previous behavior. No commit/push was performed for this follow-up.

## Verification

- Full focused backend regression: 61 passed; subsequent seller/campaign safety run:
  14 passed, including the added inactive-seller queued-delivery test (62 unique tests
  across these runs).
- Frontend: 9 component tests passed; scoped ESLint and production build passed.
- Django system checks and migration drift checks passed.
- Local seller browser session: campaigns, notifications/preferences and finance at
  390/768/1440 px, no document horizontal overflow or page exceptions. Evidence:
  `tmp/seller-campaigns-qa/result.json`.
- Initial restricted build could not download existing Google Fonts; the authorized
  network-enabled build passed. No production migration or live provider send occurred.
