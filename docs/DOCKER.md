# Docker build and deployment

Run these commands from the backend repository root, beside `Dockerfile` and
`manage.py`. The backend image contains Django/Gunicorn and the MySQL/PostgreSQL
client tools. Deploy the Next.js frontend separately.

## 1. Prepare production configuration

Copy `.env.example` to `.env`. Replace the example domains, generate a unique
`DJANGO_SECRET_KEY`, and configure the database and Redis before starting the app.
The template contains inline explanations and database alternatives.

Choose **one** database configuration:

| Choice | Settings |
| --- | --- |
| MySQL | `DB_ENGINE=mysql`, database credentials, `DB_PORT=3306` or blank |
| PostgreSQL | `DB_ENGINE=postgresql`, database credentials, `DB_PORT=5432` or blank |
| Hosted database URL | `DATABASE_URL` with the complete MySQL/PostgreSQL URL; it overrides DB_* connection values |

For hosted PostgreSQL, follow the provider's TLS requirements, for example
`?sslmode=require`. Database/Redis hosts must be reachable **from the container**.
`127.0.0.1` inside an API container points to that container, not the Docker host
or another service. Keep database and Redis credentials on the backend.

Recommended production scanner settings (antivirus is optional):

```dotenv
MEDIA_STORAGE_BACKEND=local
MEDIA_SCANNER_BACKEND=clamav
CLAMAV_HOST=clamav
CLAMAV_PORT=3310
```

Here `clamav` is the service name in the Compose example below. Use your actual
private scanner hostname when deploying it elsewhere. S3/Cloudinary accounts are
configured and verified later through Admin > Storage. The API image does not
include a running database, Redis server or ClamAV daemon.

### Run without ClamAV

For native Local/S3/Cloudinary storage, explicitly set
`MEDIA_SCANNER_BACKEND=none`. No ClamAV host/port or daemon is needed; file
validation stays enabled, but there is no antivirus protection. In the manual
Compose example below remove the `api.depends_on: clamav` entry and the ClamAV
service if you do not deploy it. Keep `clamav` for the recommended configuration.

The buyer package setup helper reads `MEDIA_SCANNER_BACKEND` and starts its
optional `antivirus` Compose profile only for `clamav`. For manual Compose starts
with ClamAV use `docker compose --profile antivirus up -d` (add the production
`-f` argument as needed). For `none`, use normal `docker compose up -d` without
that profile. Changing an already-running stack to `none` does not delete files
or automatically stop an already-running scanner; stop that service explicitly
if you no longer need it.

## 2. Build the image

```sh
docker build --pull -t store-api:1.1.0 .
```

The Dockerfile installs Python 3.12 production dependencies and native database
clients, collects Django static files, creates private directories and switches
to the unprivileged `animorax` user. Development settings are used only for the
build-time `collectstatic` command; the running image uses production settings.
Building does not run migrations, prepare the installer or start other services.

`.dockerignore` excludes real environment files, uploads, backups and Git data.
Inject production configuration at runtime; do not add private `.env` files to
the image. Compose's `env_file` understands this template's quoting/comments.
For plain `docker run --env-file`, use a separate file of bare KEY=value entries
without surrounding quotes or inline comments.

## 3. API and ClamAV on a Docker host

This example uses an already provisioned private/managed database and Redis.
Save it as `compose.deploy.yml` beside the Dockerfile:

```yaml
services:
  api:
    image: store-api:1.1.0
    build: .
    env_file:
      - .env
    environment:
      DJANGO_SETTINGS_MODULE: config.settings.production
      MEDIA_SCANNER_BACKEND: clamav
      CLAMAV_HOST: clamav
      CLAMAV_PORT: "3310"
      PRIVATE_MEDIA_ROOT: /app/private_media
      INSTALLATION_STATE_DIR: /app/.installation
      DATABASE_BACKUP_ROOT: /app/private_backups
      LOG_FILE: /app/logs/backend.log
    ports:
      - "127.0.0.1:8000:8000"
    volumes:
      - private_media:/app/private_media
      - installation_state:/app/.installation
      - private_backups:/app/private_backups
      - logs:/app/logs
    depends_on:
      - clamav
    restart: unless-stopped
  clamav:
    image: clamav/clamav:stable
    volumes:
      - scanner_signatures:/var/lib/clamav
    restart: unless-stopped
volumes:
  private_media:
  installation_state:
  private_backups:
  logs:
  scanner_signatures:
```

ClamAV port 3310 is private to the Compose network; no host port is published.
The `stable` tag can change: review upgrades and pin a tested image digest for
your release. Budget scanner memory separately from the API/database/Redis;
the official container guide recommends 4 GiB for ClamAV. Its software has no
subscription fee; hosting resources can cost extra. See the
[official ClamAV Docker guide](https://docs.clamav.net/manual/Installing/Docker.html).

Build, prepare fresh volume permissions, migrate and initialize:

```sh
docker compose -f compose.deploy.yml build api
docker compose -f compose.deploy.yml run --rm --no-deps --user 0 api sh -c 'mkdir -p /app/private_media /app/.installation /app/private_backups /app/logs && chown animorax:animorax /app/private_media /app/.installation /app/private_backups /app/logs'
docker compose -f compose.deploy.yml up -d clamav
docker compose -f compose.deploy.yml run --rm api python manage.py migrate --noinput
docker compose -f compose.deploy.yml run --rm api python manage.py seed_builtin_themes
docker compose -f compose.deploy.yml run --rm api python manage.py seed_payment_gateways
docker compose -f compose.deploy.yml run --rm api python manage.py seed_shipping_providers
docker compose -f compose.deploy.yml run --rm api python manage.py prepare_installation --if-new
docker compose -f compose.deploy.yml up -d api
docker compose -f compose.deploy.yml logs --tail=100 api clamav
```

The root command only initializes volume permissions; the API runs as its normal
unprivileged user. ClamAV can need time to download/load signatures. Wait for the
scanner to become ready before accepting uploads. Django startup does not prove
that scanning works; an unavailable scanner blocks upload acceptance.

On a fresh store, open `/install` on the
**frontend**, create the first administrator, then activate the purchase.
Existing stores stay initialized. See [FIRST_RUN_INSTALLER.md](FIRST_RUN_INSTALLER.md).

## 4. HTTPS, static files and workers

Put the API behind your HTTPS reverse proxy. Configure exact allowed hosts and
trusted origins. Enable `DJANGO_TRUST_PROXY_SSL_HEADER` only when that trusted
ingress replaces `X-Forwarded-Proto`. Keep the direct API port private.

The backend does not include WhiteNoise. Serve `/static/` from the collected
static directory through your proxy/static host. For a Docker-host deployment,
you can copy the built assets after starting the API:

```sh
docker compose -f compose.deploy.yml cp api:/app/staticfiles ./collected-static
```

Point the proxy's `/static/` location to that directory and refresh it on image
updates. Uploaded private media and database backups must remain behind their
authorized API endpoints, outside public static locations.

Run a supervised recovery worker with the same environment/private volumes:

```sh
docker compose -f compose.deploy.yml run --rm --no-deps api python manage.py run_order_recovery_worker
```

Schedule `run_scheduled_jobs` and `process_notifications --limit 200 --retry-failed`
as repeated finite batches using the same image/env/volumes. Do not register
duplicate scheduler mechanisms. See [PRODUCTION_WORKERS.md](../ops/PRODUCTION_WORKERS.md).

## 5. Render Docker deployment

1. Select the backend Git repository and the **Docker** runtime. For this separate
   repository, use the repository root as build context and `./Dockerfile` as the
   Dockerfile path. There is no separate pip/npm Build Command to add.
2. Enter actual environment values in Render's Environment panel: production
   Django settings/secret/hosts/origins, database URL or DB_* values, Redis URL,
   supplied licence configuration and the selected scanner host/port. Paste only
   the values, without surrounding quotes or inline explanatory comments.
3. Provision the database and Redis separately; provision a scanner only if clamav is selected. Render deploying this
   Dockerfile does not run `compose.redis.yml` or other Compose files. Use the
   scanner's real private hostname; `CLAMAV_HOST=clamav` works only when that name
   resolves on the actual deployment network.
4. Use a release/pre-deploy step for migrations and first-run preparation when
   your hosting plan provides one. Run the same migrate/seed/prepare commands
   listed above using `python manage.py ...`, without the Docker Compose prefix.
5. Start Gunicorn with the service's assigned port. The image's current default
   is port 8000 with one gthread worker and four threads. To use Render's port/concurrency variables,
   set this optional Docker Command:

```sh
sh -c 'exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-8000}" --workers "${WEB_CONCURRENCY:-1}" --timeout 60 --access-logfile - --error-logfile -'
```

For a **single-instance** deployment without a release command/shell, use this
Docker Command to initialize before Gunicorn starts:

```sh
sh /app/ops/render-start.sh
```

Paste this directly, without wrapping quotes or another `sh -c`. This script
runs migrations, prepares a private setup key for a fresh store and starts
Gunicorn. Copy the newly generated key from private deployment logs into
frontend `/install`, then continue with the current four-step wizard. No blocking
server-check screen is required. Owner creation and selected
provider/theme seeding happen when setup is completed. Database state permanently
closes the page and installer APIs with 404 after initialization.

The setup key expires **24 hours from generation** and is invalid immediately
after setup completion. In Render Logs, copy only the key line directly below
`This private setup key expires in 24 hours:` into **Private setup key** on the
frontend `/install` page, then click **Verify setup key**. Do not copy the label.
If the original output is lost or expired and the store is still fresh, temporarily
set Docker Command to `sh /app/ops/render-start.sh --rotate` and deploy. Copy the new
key from that deployment's logs; this command also starts the API in that same
container. Rotation invalidates the old key and starts a new 24-hour lifetime.
Restore the normal command after completing setup. An existing owner/completion
receipt keeps setup closed regardless of this flag. Keep these logs private.

For multiple replicas, run migrations once through a release job instead.
Keep local uploads and backups on writable persistent storage. Ephemeral container files do not survive replacement. Cloud uploads can
use verified S3/Cloudinary accounts; keep the database and encryption secrets stable.

Configure your static asset host/reverse proxy for Django admin static files.
Verify the public API at `/api/v1/health/` and database/cache readiness at
`/api/v1/health/ready/`. Readiness checks do not test ClamAV or payment providers.

If these requests return HTML **400** and the logs report `DisallowedHost`, set
`DJANGO_ALLOWED_HOSTS` to the exact backend hostname (no scheme or path), then
redeploy. Multiple hostnames are comma-separated. The platform-provided
`RENDER_EXTERNAL_HOSTNAME` is also allowed automatically when `RENDER=true`;
custom domains still need an explicit entry. Never use `*` to solve this error.
The frontend's server-only `API_URL` must point to this backend with `/api/v1`.

For JSON **503** with `rate_limit_unavailable`, inspect the
`Shared rate limiter unavailable` log. Configure `REDIS_URL` with the actual
reachable Redis service, not container-local `127.0.0.1`. Outside read-only demo
mode, the database fallback also requires database connectivity and all
migrations, including `common.0003_api_rate_bucket`. Read-only demos require
Redis because their database cannot accept rate-bucket writes. Keep request
protection enabled while correcting the configuration.

## 6. Existing Compose examples and troubleshooting

| File/issue | Behavior or action |
| --- | --- |
| `compose.redis.yml` | Local Redis only; no backend, database or scanner. |
| `compose.staging.yml` | MySQL + Redis + API + recovery worker; uses legacy custom_http media/scan bridges. Supply its STAGING_* secrets and HTTPS bridge configuration. It does not provision ClamAV or a full HTTPS production stack. |
| PostgreSQL with Docker | Use the native PostgreSQL/URL configuration in the API environment; the existing MySQL staging file does not select PostgreSQL automatically. |
| `Configure ClamAV for native storage...` after image export | Build completed; production rejected a runtime scanner value. Remove/replace explicit signature-only configuration with clamav and configure the actual service. |
| `scanner_unavailable` during upload | Check ClamAV host, private network, port, loaded signatures and available memory. Starting Django alone does not start the scanner. |
| HTTPS redirect loop | Check trusted proxy protocol headers and HTTPS redirect configuration. |
| Database/Redis connection refused | Use container-reachable hosts; check credentials, TLS, firewall and service readiness. |
| Permission denied for media/backups/logs | Check named-volume ownership and the configured private paths. |
| Missing relations/tables | Apply the existing migrations to the selected database before serving requests. |
| Admin page has missing CSS | Configure serving of collected `/static/` assets; Gunicorn alone does not serve them in production. |

For upgrades, back up the database/media, build the matching release, apply
migrations once, refresh static assets and recreate the API/workers while keeping
volumes and stable secrets. Native backups must match the selected engine; see
[MYSQL.md](MYSQL.md), [POSTGRESQL.md](POSTGRESQL.md) and [DATABASE_ADMIN.md](DATABASE_ADMIN.md).

These instructions were checked against the repository configuration. Docker
image execution and actual Render infrastructure must be verified on a host with
Docker and the selected database/cache/scanner services available.
