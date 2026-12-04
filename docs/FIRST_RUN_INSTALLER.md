# First-run installer

The frontend `/install` page is public on a fresh, configured database. It does
not require a customer/admin login or purchase activation, and the initial
bootstrap endpoints are exempt from the demo write block. Every setup mutation
still requires the private setup key and an unfinished, user-free installation.
Normal storefront/admin APIs retain their existing permissions and demo policy.

## Prepare the stack

Configure the empty MySQL or PostgreSQL database, Redis, stable Django secret, public URL,
allowed hosts and production HTTPS/scanner environment first. The browser does
not rewrite database passwords or install system services.

```sh
python manage.py migrate
python manage.py prepare_installation
```

The command prints a random private setup key valid for 24 hours. Only its digest
is stored in the private `.installation/setup.json` file. Keep the directory
persistent, writable by Django and outside public/static roots. Do not publish
the key or administrator credentials. `--rotate` replaces an unused key only;
`--if-new` lets deployment scripts skip an already initialized database safely.

## Browser steps

1. Enter the setup key. It is kept in page memory, never localStorage or a URL.
2. Resolve required runtime, database/migration, secret, private-media, Redis and
   production HTTPS/scanner checks. SMTP configuration is reported separately.
3. Enter company/contact/dispatch details, store name, business model, country,
   currency, languages, tax mode/rate and initial administrator credentials.
   Optionally create manual flat-rate or free domestic delivery.
4. Choose the existing business switches and numeric limits. These are saved
   into the same business-settings model used by admin and the business APIs.
5. Choose the initial theme and the services to configure after signing in.
6. Review and confirm once. Then sign in and activate the purchase normally.

The backend applies strict serializers, password rules and model validation.
Initialization creates a super administrator, approved in-house seller, default
warehouse, optional manual domestic shipping, standard tax category, branding,
languages, business settings, theme assignment and permanent completion receipt
inside one transaction. A database connection-owned advisory lock serializes competing
requests. Passwords are hashed; setup keys/passwords are never included in the
saved configuration summary.

## One-time closure

- Completion consumes the key and saves an independent `InitialSetup` database
  receipt. The frontend page and configuration/completion APIs return 404 afterward.
- Existing accounts close setup too. Upgrades mark established databases as
  initialized without replacing their accounts or settings.
- Deleting the original administrator or losing the filesystem marker does not
  reopen setup while its database completion receipt exists.
- There is no web reset/reinstall endpoint. `prepare_installation --rotate`
  refuses to reopen an existing/completed store.
- The public status endpoint remains a no-store availability boolean so the
  frontend can return 404; it does not expose setup forms, credentials or data.

## APIs

| Method | Backend path | Permission |
| --- | --- | --- |
| GET | `/api/v1/install/status/` | Availability only |
| GET | `/api/v1/install/configuration/` | Fresh store + `X-Installation-Key` |
| POST | `/api/v1/install/complete/` | Fresh store + setup key + validated input |
| GET | `/api/v1/admin/licence/setup-summary/` | Authenticated administrator |

The frontend uses fixed `/api/install/configuration` and `/api/install/complete`
proxies. Completion requires same-origin JSON and is limited to 64 KiB. Production
setup requires HTTPS. The key does not grant access to normal business APIs.

## External services

Selected payment/carrier definitions are registered inactive. The admin setup
summary records the chosen services; real credentials, callbacks and provider
verification are configured using the existing admin tools. Local media stays
the default until S3/Cloudinary is verified. First setup never bypasses the
signed licence check. Activate before enabling the store's read-only demo mode;
after setup that mode retains its normal business-write restrictions.
