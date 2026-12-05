# Production processes

These files are deployment configuration. They do not start services during development.

Use MySQL, a configured backend environment and the production requirements. Fill the required blank keys from `backend/.env.example`; `DJANGO_SECRET_KEY` must be a unique random value of at least 50 characters. Keep gateway/carrier/SMTP credentials on Django, never in Next.js. Configure the selected provider environment-variable names in admin.

For the supplied units, install the backend at `/opt/animorax/backend`, create an `animorax` service user, and put its readable environment file at `/etc/animorax/backend.env`. Set `DJANGO_SETTINGS_MODULE=config.settings.production`, database credentials, allowed hosts, public origins and integration settings. Set `DJANGO_TRUST_PROXY_SSL_HEADER=true` only behind a trusted reverse proxy that strips incoming forwarded-protocol headers and sets its own. Expose Django only through that proxy.

Install dependencies and apply migrations before enabling workers:

```sh
.venv/bin/pip install -r requirements/production.txt
.venv/bin/python manage.py migrate --noinput --settings=config.settings.production
```

Production process commands:

```sh
# Long-running recovery worker; interval/on-off are controlled in admin Business settings.
.venv/bin/python manage.py run_order_recovery_worker --settings=config.settings.production
# One delivery batch, including bounded retries of failed notifications.
.venv/bin/python manage.py process_notifications --limit 200 --retry-failed --settings=config.settings.production
# One publication, ERP, AI, invoice and media relocation/cleanup batch.
.venv/bin/python manage.py run_scheduled_jobs --settings=config.settings.production
```

Media storage is configured in **Admin → Storage**. See [media storage](../docs/MEDIA_STORAGE.md) for Local/S3/Cloudinary setup, encrypted credentials and how updated images move without breaking existing files. ClamAV is recommended for native storage; MEDIA_SCANNER_BACKEND=none explicitly disables antivirus while retaining upload validation. The scheduled batch retries file transfers and deletions; keep the scheduled timer enabled.

Use systemd to supervise recovery and repeat the two batches without overlapping the same unit:

```sh
sudo install -m 0644 ops/systemd/animorax-* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now animorax-order-recovery.service animorax-notifications.timer animorax-scheduled.timer
```

Use one recovery deployment mechanism: systemd, the existing cron entry, or the Windows scheduled task. Do not install all three. Recovery claims its admin-configured schedule in MySQL. Publication and delivery use existing database queues/claims; optional services still require their real credentials and admin feature toggles. SMTP requires `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` and mail-server settings.

Inspect failures through the application log or `journalctl -u animorax-order-recovery -u animorax-notifications -u animorax-scheduled`. Configure `LOG_FILE` to a writable path. A frontend/backend deployment must use HTTPS and secure cookies. Redis connection and fallback settings are documented by their keys in the environment example; credentials and URLs are never printed by these commands.

Error logs default to `backend/logs/animorax.log`, 10 MiB rotation and five backups. Set `LOG_FILE`, `LOG_FILE_MAX_BYTES`, `LOG_FILE_BACKUP_COUNT` and `LOG_FILE_LEVEL` to override. Keep this directory outside public media/static roots and writable by the service account. Console logging remains enabled for the process supervisor.

Sentry is opt-in: install the updated requirements, set `SENTRY_DSN`, `SENTRY_ENVIRONMENT` and optionally `SENTRY_RELEASE`. Tracing is disabled unless `SENTRY_TRACES_SAMPLE_RATE` is a number from 0 to 1. With an empty DSN no SDK is initialized. Request bodies, headers, cookies, query strings, user identity and local stack variables are excluded from outgoing reports.
