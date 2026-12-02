# AnimoraX Backend

Production-ready Django REST API for the AnimoraX multi-vendor marketplace.

**Current release:** `1.1.0`
**API version:** `v1`  
**Companion website:** [sagar9098/AnimoraX_website](https://github.com/sagar9098/AnimoraX_website)

## What is included

- Customer, seller, Admin, and Super Admin role workflows
- OTP registration, password reset, JWT rotation, logout, and token revocation
- Catalogue, dynamic attributes, products, variants, inventory, and warehouses
- Guest/customer carts, coupons, checkout quotes, multi-seller orders, and stock reservations
- Razorpay, Stripe, PayPal, PhonePe, COD, refund, shipping, tracking,
  reverse-pickup, and webhook workflows
- Returns, reviews, notifications, support tickets, seller finance, and settlements
- Purpose-bound private uploads with signed targets, malware scanning, atomic claims, and authorized downloads
- Homepage composition and a ten-theme scheduling/versioning engine
- Customer/author licensing modes with Ed25519-signed entitlements
- OpenAPI schema, Swagger UI, health/readiness checks, request IDs, throttling, and operational logging

## Technology and supported versions

| Component | Supported version |
| --- | --- |
| Python | 3.12+ |
| Django | 5.2.x |
| Django REST Framework | 3.16.x |
| MySQL | 8.0.16+; MySQL 8.4 used by Compose |
| Redis | 7+ |
| Gunicorn | 23.x |
| API/product release | 1.1.0 |

Runtime dependencies are pinned to compatible ranges in
`requirements/base.txt`; development and production additions live in
`requirements/development.txt` and `requirements/production.txt`.

## Repository layout

```text
apps/                  Domain applications and tests
config/settings/       Base, development, and production settings
config/urls.py         API, schema, Swagger, and Django Admin routes
loadtests/             Locust workload
ops/                   Predeploy, backup, and restore scripts
requirements/          Python dependency sets
compose.staging.yml    MySQL/Redis/API staging stack
Dockerfile             Non-root production API image
manage.py              Django command entrypoint
```

## Local development

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/sagar9098/AnimoraX_backend.git
cd AnimoraX_backend
python -m venv .venv
```

Activate it:

```powershell
.\.venv\Scripts\Activate.ps1
```

or:

```bash
source .venv/bin/activate
```

### 2. Install dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements/development.txt
```

### 3. Configure the environment

Copy the template to use local MySQL and enter the credentials for your
database user. Development without a database configuration falls back to
SQLite. See [MySQL setup](docs/MYSQL.md) for engine requirements.

```powershell
Copy-Item .env.example .env
```

```bash
cp .env.example .env
```

Never commit `.env`, credentials, databases, `private_media/`, or provider
tokens. Replace every placeholder before using production settings.

### 4. Initialize and run

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_builtin_themes
python manage.py runserver 127.0.0.1:8000
```

Useful URLs:

| URL | Purpose |
| --- | --- |
| `http://127.0.0.1:8000/api/v1/health/` | Liveness |
| `http://127.0.0.1:8000/api/v1/health/ready/` | Database/cache readiness |
| `http://127.0.0.1:8000/api/v1/schema/` | OpenAPI document |
| `http://127.0.0.1:8000/api/v1/docs/` | Swagger UI |
| `http://127.0.0.1:8000/admin/` | Django administration |

Import the [Postman collection](docs/AnimoraX.postman_collection.json) and
follow the [Postman guide](docs/POSTMAN.md) for login and API workflows.

The companion website expects `http://127.0.0.1:8000/api/v1` by default.

## Environment reference

The complete, commented reference is `.env.example`. Important groups are:

| Group | Variables |
| --- | --- |
| Django | `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` |
| MySQL | `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` |
| Cache | `REDIS_URL`, `CACHE_KEY_PREFIX`, `CACHE_DEFAULT_TIMEOUT` |
| Private media | `MEDIA_STORAGE_*`, `MEDIA_SCANNER_*`, `MAX_UPLOAD_SIZE` |
| Licensing | `LICENSE_SERVER_ROLE`, Ed25519 keys, Envato author settings |
| Notifications | SMTP values, `NOTIFICATION_SMS_*`, `NOTIFICATION_PUSH_*` |
| Payments | Razorpay, Stripe, PayPal, and PhonePe credential variables |
| Security | HTTPS, HSTS, throttle, cookie, and trusted-origin values |

Production fails closed unless private media uses the `custom_http` storage
and scanner backends with HTTPS sign-upload, sign-download, delete, and scan
endpoints. Secrets are read from environment variables and must come from a
secret manager in production.

## Docker

Docker Engine with Compose v2 is required. The included staging topology runs
MySQL 8.4, Redis 7, and the non-root Gunicorn API image.

Create a private `.env` containing at minimum:

```dotenv
STAGING_DB_PASSWORD=replace-with-a-long-random-password
STAGING_REDIS_PASSWORD=replace-with-a-long-random-password
DJANGO_SECRET_KEY=replace-with-a-long-random-secret
DJANGO_ALLOWED_HOSTS=api.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://app.example.com
MEDIA_STORAGE_SIGN_ENDPOINT=https://media.example.com/v1/sign-upload
MEDIA_STORAGE_DOWNLOAD_ENDPOINT=https://media.example.com/v1/sign-download
MEDIA_STORAGE_DELETE_ENDPOINT=https://media.example.com/v1/delete-object
MEDIA_STORAGE_TOKEN=replace-with-storage-token
MEDIA_SCANNER_ENDPOINT=https://scanner.example.com/v1/scan-object
MEDIA_SCANNER_TOKEN=replace-with-scanner-token
```

Then build, migrate, and start:

```bash
docker compose -f compose.staging.yml build
docker compose -f compose.staging.yml run --rm api python manage.py migrate
docker compose -f compose.staging.yml run --rm api python manage.py seed_builtin_themes
docker compose -f compose.staging.yml up -d
docker compose -f compose.staging.yml ps
```

Inspect health and logs:

```bash
docker compose -f compose.staging.yml logs -f api
curl http://127.0.0.1:8000/api/v1/health/
```

The Compose port is intended to sit behind an HTTPS reverse proxy. Do not expose
MySQL or Redis publicly. Docker was unavailable on the release workstation,
so image execution must be confirmed in CI or on the deployment host.

## Verification

Run every gate before pushing:

```bash
python -m ruff format . --check
python -m ruff check .
python manage.py check
python manage.py makemigrations --check --dry-run
python -m pytest -q -W error
```

Release 1.0.0 baseline verification: **202 backend tests passed** with warnings
treated as errors, Ruff passed, and migration drift was absent. Release 1.1.0
adds the multi-gateway contract and selection regressions documented below.

The GitHub Actions workflow repeats formatting, lint, Django checks, migration
drift detection, the warning-strict test suite, and Docker image compilation.

## Production operations

Before deployment:

```bash
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py check --deploy --settings=config.settings.production
```

Run these commands from supervised workers or scheduled jobs:

```bash
python manage.py process_notifications --limit 100 --retry-failed
python manage.py cleanup_media_assets
```

- Run `process_notifications` frequently enough for the required delivery SLA.
- Run `cleanup_media_assets` daily.
- Use `ops/predeploy.ps1` as the release gate.
- Use `ops/backup.ps1` and `ops/restore.ps1` for MySQL backup/restore; see docs/MYSQL.md for client tools and empty-target requirements.
- Retain request-ID-correlated logs and alert on readiness, HTTP 5xx, payment,
  shipping, scanner, and notification failures.
- Take and verify a backup before migrations or upgrades.

## Payment gateways and coupons

AnimoraX uses one payment model, provider registry, webhook endpoint, refund
service, and audit trail. Razorpay, Stripe, PayPal, and PhonePe are adapters
inside that existing system; no gateway stores credentials in the database.

Create providers through Django Admin or
`/api/v1/admin/payments/providers/`. The credential fields contain
environment-variable **names**, never secret values.

| Adapter | Coverage | Credential mapping | Checkout |
| --- | --- | --- | --- |
| `razorpay` | India and Razorpay-enabled markets | key ID, key secret, webhook secret | Embedded Razorpay Checkout |
| `stripe` | International; account-enabled countries/currencies/methods | secret key, webhook signing secret | Stripe-hosted Checkout |
| `paypal` | International PayPal-supported markets/currencies | client ID, client secret, webhook ID | PayPal-hosted approval |
| `phonepe` | India; INR, UPI/cards/wallet/net banking | client ID, client secret, SHA webhook username/password reference | PhonePe-hosted checkout |

Safe configuration example:

```json
{
  "base_url": "https://api.stripe.com/v1",
  "return_url": "https://app.example.com/account/orders/{order_id}?payment={payment_id}",
  "cancel_url": "https://app.example.com/account/orders/{order_id}?payment={payment_id}",
  "supported_countries": ["US", "GB", "CA", "AU"],
  "supported_currencies": ["USD", "GBP", "CAD", "AUD"],
  "timeout_seconds": 10
}
```

Use the provider's sandbox URL during acceptance. PhonePe additionally needs
`auth_url` and `client_version`; configure its dashboard webhook in SHA
username/password mode. PayPal's `webhook_secret_env_var` points to its
dashboard webhook ID. Empty country/currency arrays mean the merchant accepts
the provider/account defaults; PhonePe defaults strictly to `IN` and `INR`.
The backend rechecks country and currency before creating the payment.

Customers select an eligible active gateway through the existing
`POST /api/v1/payments/` request's optional `provider` code. All adapters
verify the provider order, payment reference, exact amount, and currency on the
server. Raw signed webhooks are deduplicated through the existing webhook event
model. Refunds retain the existing idempotency and refundable-balance rules.

Coupons already exist and were not recreated. Admin-managed coupons support:

- fixed or percentage discounts and an optional maximum discount;
- activation schedules, minimum order value, total usage limits, and per-user limits;
- case-insensitive codes, cart apply/remove, guest-to-customer cart merge;
- backend-owned allocation across order lines, tax/quote recalculation,
  immutable order snapshots, and redemption records.

Apply or remove a code at `/api/v1/cart/coupon/`; manage coupons in Django
Admin. The client never supplies trusted prices or discount totals.

## Website integration

The browser application should use its server-only setting:

```dotenv
ANIMORAX_API_URL=https://api.example.com/api/v1
ANIMORAX_APP_ORIGIN=https://app.example.com
```

Browser traffic goes through the website's same-origin `/api/backend/*` proxy.
JWT access/refresh values are held in secure HttpOnly cookies by that proxy;
they should not be placed in browser storage.

For end-to-end tests, clone both repositories as siblings:

```text
workspace/
  AnimoraX_backend/
  AnimoraX_website/
```

The website Playwright configuration starts this backend from
`../AnimoraX_backend/manage.py`.

## Versioning and changes

- Release tags use semantic versions, for example `v1.0.0`.
- Update this README and the OpenAPI version when requirements or commands change.
- Run the full verification block before committing.
- Use descriptive Conventional Commit messages such as
  `fix: reject quarantined remote uploads` or
  `feat: add seller settlement endpoint`.
- Do not force-push `main`; review migrations and environment changes carefully.

## Security

Report security issues privately to the repository owner. Do not open a public
issue containing credentials, purchase codes, customer data, private upload
URLs, or provider responses.

## License

Copyright © 2026 AnimoraX. All rights reserved. Distribution and use are subject
to the applicable AnimoraX/CodeCanyon license.
