# AnimoraX Backend

Django REST API for the AnimoraX multi-vendor marketplace, serving customer,
seller, administrator, support and delivery representative web workspaces.

**Product release:** 1.1.0 · **API version:** v1

**Companion frontend:** [AnimoraX Website](https://github.com/sagar9098/AnimoraX_website)

## Features

| Area | Included functionality |
| --- | --- |
| Accounts | OTP registration/recovery, social-login integrations, profiles, seller onboarding with generated slugs, roles, block/unblock and account deletion |
| Catalogue | Categories, brands, units, attributes, variants, specifications, approval, translations and bulk import/export |
| Inventory | Warehouses, adjustments, stock reservations, release/consumption and transaction history |
| Checkout/orders | Guest/customer carts, coupons, server-priced quotes, multi-seller orders, controlled edits, extra-payment collection and stock-hold recovery |
| Payments/finance | 14 gateway adapters, COD, offline review, wallet, loyalty/referrals, commissions, ledgers, settlements and withdrawals |
| Fulfilment | Per-store accounts, zones, rates, carrier bridges, labels, tracking, delivery verification and returns |
| Business tools | POS/held carts, confirmed card/bank receipts, expenses and paginated CSV/XLSX/PDF reports |
| Engagement | Reviews, messages, follows, restock alerts, support tickets, newsletters and notifications |
| Storefront | Homepage/store composition, branding, optional image CDN, SEO, blog/FAQs and language/currency settings |
| Themes | 11 built-in themes, light/dark palettes, previews, versions, assignments, publishing and rollback |
| Integrations | OTP, SMTP, Firebase push, optional AI tools and scoped ERP tokens/webhooks |
| Operations | MySQL migrations, Redis caching, rate limits, demo restrictions, private media, logging and supervised jobs |

Features depend on administrator settings, ownership permissions and provider
capabilities. Native mobile applications are outside this repository's scope.

## Requirements

| Component | Requirement |
| --- | --- |
| Python | 3.12+ |
| Django | >=5.2.20, <5.3 |
| Django REST Framework | >=3.18.3, <3.19 |
| MySQL | 8.0.16+; InnoDB and utf8mb4; staging Compose uses 8.4 |
| Redis | Redis-compatible shared service; supplied examples use Redis 7 or 8.2 |
| Production API server | Gunicorn 23.x behind a trusted HTTPS reverse proxy |

MySQL is the supported database. **SQLite and MariaDB are not supported; there
is no SQLite fallback.** See [MYSQL.md](docs/MYSQL.md).

Dependency ranges are in [requirements/base.txt](requirements/base.txt).
Install the platform's MySQL client headers/libraries if mysqlclient requires
them. Native mysql/mysqldump tools are also needed for backup/restore.

## Repository layout

~~~text
apps/                  Domain models, services, APIs, migrations and tests
config/settings/       Environment-based development/production settings
config/db/             MySQL backend compatibility and checks
docs/                  Database, API, integration and security guides
ops/                   Worker units, predeploy and backup/restore scripts
requirements/          Base, development and production dependencies
compose.redis.yml      Loopback-only local Redis example
compose.staging.yml    MySQL, Redis, API and recovery-worker example
Dockerfile             Non-root Gunicorn API image
manage.py              Django management commands
~~~

## Local setup

Run commands from the backend repository.

### 1. Install and configure

~~~bash
git clone https://github.com/sagar9098/AnimoraX_backend.git
cd AnimoraX_backend
python -m venv .venv
~~~

Windows PowerShell:

~~~powershell
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
~~~

Linux/macOS:

~~~bash
source .venv/bin/activate
cp .env.example .env
~~~

~~~bash
python -m pip install -r requirements/development.txt
~~~

Create a dedicated MySQL database and application user following
[MYSQL.md](docs/MYSQL.md). Fill the copied environment file:

~~~dotenv
DJANGO_SETTINGS_MODULE=config.settings.development
DJANGO_DEBUG=true
DJANGO_SECRET_KEY=<unique-random-secret>
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
DB_ENGINE=django.db.backends.mysql
DB_NAME=animorax
DB_USER=<application-database-user>
DB_PASSWORD=<application-database-password>
DB_HOST=127.0.0.1
DB_PORT=3306
REDIS_URL=redis://127.0.0.1:6379/0
PUBLIC_SITE_URL=http://localhost:3000
READ_ONLY_DEMO=false
~~~

Replace angle-bracket placeholders. Keep a stable random secret so signed data
and sessions survive restarts. Never commit the configured environment file.

For local Redis with Docker:

~~~bash
docker compose -f compose.redis.yml up -d
~~~

Alternatively use an existing Redis-compatible service. The local Compose file
binds its unauthenticated development service to 127.0.0.1; keep it private.

### 2. Initialize and run

~~~bash
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_builtin_themes
python manage.py seed_payment_gateways
python manage.py seed_shipping_providers
python manage.py runserver 127.0.0.1:8000
~~~

Payment/carrier seeds preserve existing configurations and add missing
providers disabled. Configure credentials, return URLs and webhooks before
enabling them. Keep migrations as the schema source.

Development settings default to the author licensing role. Buyer production
installations use customer mode and configure their licence server.

### 3. Optional demo data

For a disposable development database only:

~~~bash
python manage.py seed_demo_data
python manage.py seed_showcase_data
python manage.py seed_reference_home
~~~

These commands modify accounts, catalogue, orders and settings. The showcase
and reference-home commands require the base demo catalogue. Read
[SHOWCASE_DATA.md](docs/SHOWCASE_DATA.md) and the command sources first.
Demo seeding is not a production upgrade procedure.

## API access

| Path | Purpose |
| --- | --- |
| /api/v1/health/ | Liveness |
| /api/v1/health/ready/ | Database/cache readiness |
| /api/v1/schema/, /api/v1/docs/ | OpenAPI schema / Swagger UI |
| /admin/ | Django administration; separate from Next.js admin |
| /api/v1/auth/ | Authentication, profile and seller onboarding |
| /api/v1/products/, /api/v1/catalogue/ | Public catalogue |
| /api/v1/cart/, /api/v1/checkout/, /api/v1/orders/ | Commerce workflows |
| /api/v1/payments/, /api/v1/shipping/, /api/v1/returns/ | Payment and fulfilment |
| /api/v1/seller/, /api/v1/admin/ | Role/ownership-protected operations |
| /api/v1/marketplace/, /api/v1/themes/ | Marketplace features and theme resolution |

Endpoints enforce their own authentication, ownership and feature settings.
The backend root is not an endpoint directory. Use the schema and
[Postman guide](docs/POSTMAN.md) for contracts.

Browser traffic goes through the frontend's same-origin /api/backend/* proxy.
Django remains authoritative for validation, prices, inventory and permissions.

## Payments and shipping

Registered online adapters: **Razorpay, Stripe, PayPal, PhonePe, Paystack,
Flutterwave, Mercado Pago, bKash, SSLCOMMERZ, PayTabs, Paymob, Paytm, LiqPay and
senangPay**. COD, configurable offline submissions and wallet flows are also
available when enabled.

Provider records store environment-variable names, not secret values.
Configure backend credentials, country/currency eligibility, HTTPS return URLs
and webhooks. Verification/refund capabilities vary by adapter. Merchant
accounts, fees and real sandbox acceptance are the buyer's responsibility.

Shipping options include **Delhivery, Shiprocket, DTDC, XpressBees, DHL Express,
Australia Post, Canada Post, USPS, Royal Mail, Easyship, Shippo, EasyPost and
Sendcloud**, plus manual/custom HTTP.

Named carrier connectors use a **configured HTTP bridge contract**, not
separate turnkey native SDK integrations. A compatible bridge and credentials
are required for rates, labels, tracking, customs and reverse pickup.

- [Payment and delivery configuration](docs/PAYMENTS_DELIVERY.md)
- [Regional payments, push and reports](docs/REGIONAL_PAYMENTS_PUSH_REPORTS.md)
- [Store shipping](docs/STORE_SHIPPING.md)
- [Delivery partners](docs/DELIVERY_PARTNERS.md)

## Cache, rate limits and demo mode

Selected read APIs use Redis TTLs and coordinated cache fills. Normal mode can
fall back to database-backed reads if Redis is unavailable.

Per-user/IP token buckets default to capacity 60 and refill one token/second;
endpoint-specific login/OTP throttles also apply. Redis failure uses a shared
MySQL limiter fallback. If both shared stores fail, production can return 503.

READ_ONLY_DEMO defaults to false. Enable it in both backend and frontend
environments and restart them for strict showcase restrictions. It blocks
mutations, including login/refresh, checkout, uploads and webhooks, plus
export/backup paths. It provides no authentication bypass. Strict demo reads
require Redis; seed data first and disable background writers for a frozen demo.

[SECURITY_CONTROLS.md](docs/SECURITY_CONTROLS.md) covers trusted proxy CIDRs,
client-IP forwarding, session refresh, outbound URL validation, private media
and the optional public-image CDN.

## Production deployment

Install requirements/production.txt and set
DJANGO_SETTINGS_MODULE=config.settings.production in the service environment.
Configure:

- A unique DJANGO_SECRET_KEY of at least 50 characters.
- MySQL, Redis, allowed hosts, public site URL and trusted origins.
- HTTPS ingress and secure cookies.
- MEDIA_STORAGE_BACKEND=custom_http and MEDIA_SCANNER_BACKEND=custom_http,
  with HTTPS signing/download/delete/scan endpoints and server-only tokens.
- Licensing and the selected payment, OTP, SMTP, carrier and optional services.
- Writable private log/media paths, backups and worker supervision.

Only enable DJANGO_TRUST_PROXY_SSL_HEADER behind a trusted proxy that replaces
forwarding headers. Keep database/cache/application ports private.

~~~bash
python -m pip install -r requirements/production.txt
python manage.py migrate --noinput --settings=config.settings.production
python manage.py collectstatic --noinput --settings=config.settings.production
python manage.py check --deploy --settings=config.settings.production
gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 60
~~~

Gunicorn must inherit the production settings environment.

### Background processes

~~~bash
# Long-running recovery worker
python manage.py run_order_recovery_worker --settings=config.settings.production

# Schedule these finite batches
python manage.py process_notifications --limit 200 --retry-failed --settings=config.settings.production
python manage.py run_scheduled_jobs --settings=config.settings.production
python manage.py cleanup_media_assets --settings=config.settings.production
~~~

Recovery enablement, interval and timeouts are administrator-controlled.
Use one recovery scheduler mechanism. Systemd instructions and log/Sentry
configuration are in [PRODUCTION_WORKERS.md](ops/PRODUCTION_WORKERS.md).

### Docker

[compose.staging.yml](compose.staging.yml) runs MySQL, Redis, the API and a
recovery worker. It is a staging example, not a complete HTTPS deployment.

Set STAGING_DB_ROOT_PASSWORD, STAGING_DB_PASSWORD, STAGING_REDIS_PASSWORD,
DJANGO_SECRET_KEY, hosts/origins and the media endpoints/tokens referenced by
the file. Adapt ingress, licensing and notification configuration to the host.

~~~bash
docker compose -f compose.staging.yml build
docker compose -f compose.staging.yml run --rm api python manage.py migrate
docker compose -f compose.staging.yml up -d
~~~

Provision notification/scheduled/media-cleanup supervision separately; the
Compose example does not start all these processes.

### Backups and upgrades

Use native MySQL backup, verification and guarded restore commands in
[MYSQL.md](docs/MYSQL.md). Restore to a separate empty database and verify it.
Back up before migrations: MySQL schema operations do not offer a
transaction-wide rollback for a failed migration.

Deploy compatible frontend/backend releases and migrate before serving new
code. Licensing provides update notices/downloads; automatic OTA installation
is not included.

## Licensing

Customer mode uses LICENSE_SERVER_ROLE=customer, LICENSE_SERVER_URL,
LICENSE_PRODUCT_CODE and LICENSE_ED25519_PUBLIC_KEY. Activate through the
frontend's Licence & updates screen.

Author mode manages products, releases and activations and requires signing,
purchase-protection and Envato author configuration. Author private keys must
remain on the author server, never in buyer environments.

## Verification

Available checks for the intended development/staging environment:

~~~bash
python -m ruff format . --check
python -m ruff check .
python manage.py check
python manage.py makemigrations --check --dry-run
python -m pytest -q
~~~

Use ops/predeploy.ps1 for the stricter gate. Tests need a MySQL test database
and suitable test-only privileges. These commands are documentation, not a new
test result. Historical test counts are omitted.

Contract tests do not replace real provider sandbox acceptance. Verify TLS,
containers, workers, load, monitoring and restored backups on the target host.

## Licence and security reporting

Copyright © 2026 AnimoraX. Distribution/use are subject to the applicable
AnimoraX/CodeCanyon licence.

Keep .env, private keys, SQL dumps, logs and private media out of Git. Report
security issues privately without credentials, purchase codes or customer data.
