# First-run installer

After configuring MySQL or PostgreSQL and running `python manage.py migrate`,
run `python manage.py prepare_installation` and open the frontend `/install`
page. Enter the private server-generated setup key. No login or blocking
server-check step is required. Database/provider credentials remain in the backend environment.

## Private setup access

`prepare_installation` prints a key valid for 24 hours. Only its SHA-256 digest
is stored in the private INSTALLATION_STATE_DIR/setup.json file. Keep this path
persistent, writable by the backend and outside public/static roots. The browser
keeps the supplied key in memory and sends it in X-Installation-Key to the fixed
setup proxy. Configuration and completion both require backend verification;
completion rechecks the key inside the database setup lock.

Use `prepare_installation --rotate` to replace an unused/expired key. Existing
accounts/completed installations cannot be reopened. Never publish the key or
put it into a URL, frontend env, localStorage or reviewer credentials.

### Exactly where to copy the key

Run these commands in the **core backend**, not the separate licence-server:

```sh
python manage.py migrate --noinput
python manage.py prepare_installation
```

Copy only the generated line immediately below
`Open your frontend /install page. This private setup key expires in 24 hours:`.
Paste it into **Private setup key** at your frontend `/install` page and click
**Verify setup key**. The current four-step wizard then opens. This key is not
your purchase code, Django secret or licence signing key.

The key expires **24 hours from generation**, not from opening the page. It is
also checked when submitting the final step: an expired key cannot complete setup.
Rotation invalidates the previous key immediately and gives the replacement a
new 24-hour lifetime. Completing setup invalidates all installer access immediately,
even if time remains. Refreshing/restarting does not extend a persisted key's expiry.

The original key cannot be recovered from its saved digest. On a still-fresh
store, run `python manage.py prepare_installation --rotate` if it is lost or expired.
The buyer Docker setup helper prints it in the terminal. For Docker rotation use
`docker compose run --rm backend python manage.py prepare_installation --rotate`
(add `-f docker-compose.prod.yml` for the production stack).

On Render use `sh /app/ops/render-start.sh` as the backend Docker Command. Copy
the newly generated key from that deployment's private logs, immediately below
the same message. Without shell access, a lost/expired key on an unfinished store
can be replaced by deploying with `sh /app/ops/render-start.sh --rotate`; the
script prints the new key and starts the API in the same container. After setup,
restore the normal command. Neither command reopens a database with existing users.

## Browser steps (after key verification)

1. Enter store, company, dispatch, language, tax and administrator details.
2. Choose business features and limits.
3. Choose the initial theme and integrations to configure later.
4. Review and create the administrator.

Backend serializers validate passwords, amounts and feature dependencies.
Setup creates the administrator, in-house seller, warehouse, store settings,
initial theme, selected provider definitions and optional manual delivery.

## One-time access

The backend checks database state on every installer request. Once an account
or an `InitialSetup` completion receipt exists, the page and all setup APIs
return 404. Deleting the original administrator does not reopen a completed
installation. A database advisory lock and atomic transaction prevent concurrent
initialization. Setup reads are rate-limited to 30/min and completion to 5/hour,
in addition to the shared token bucket. The completion receipt survives restarts.

The frontend proxy keeps same-origin JSON checks and a 64 KiB request limit.
The public configuration response contains available choices, not database
hostnames, usernames, passwords or provider credentials.

| Method | Endpoint | Availability |
| --- | --- | --- |
| GET | `/api/v1/install/status/` | Fresh store only |
| GET | `/api/v1/install/configuration/` | Fresh store + X-Installation-Key |
| POST | `/api/v1/install/complete/` | Fresh store + X-Installation-Key + validated input |

## After installation

Sign in and activate the purchase. Configure real payment, carrier, email and
other integration credentials through admin before using those services.
Cloud storage remains Local until the selected S3 or Cloudinary account is
verified. The installer does not bypass purchase licensing or ordinary admin
permissions. `prepare_installation --if-new` prepares fresh stores during deployment and
leaves existing installations closed. The Render startup script runs it after
migrations.
