
## Separate seller web theme - 22 December 2026

- Added seller_panel as a separate assignment/resolution target and browser cache. Seller routes no longer resolve customer_website assignments. A seller assignment takes priority over the shared global fallback.
- Orbit Desk now supports admin_panel and seller_panel, while remaining unavailable to customer website and native-app targets. Seller layout imports its full workspace CSS; admin theme gallery and web draft builder expose Seller web panel.
- New file: backend/apps/themes/migrations/0008_alter_themeassignment_scope.py. Updates published Orbit Desk supported scopes without auto-changing active assignments. Applied locally; required in production before publishing to Seller web panel.
- Verification: focused backend checks, four frontend runtime tests, TypeScript and scoped lint (one existing effect-dependency warning). Authenticated seller browser visuals not exercised.
