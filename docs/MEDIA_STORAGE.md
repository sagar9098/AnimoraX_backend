# Media storage

Open **Admin → Storage** (`/admin/storage`). Only unrestricted administrators can read or change storage configuration.

Choose one default: **Local**, **S3**, or **Cloudinary**. Local is available immediately. Save the remote provider's credentials before selecting it. Activation verifies a private upload, download and deletion; verification failure leaves the existing default unchanged.

- S3: bucket, AWS region, access key ID and secret access key; optional session token. The credentials need object upload/read/delete permission, including deletion of specific versions when bucket versioning is enabled. Arbitrary S3 endpoint URLs are not accepted.
- Cloudinary: cloud name, API key and API secret. Files are uploaded as authenticated raw assets to preserve their original bytes. The account must allow delivery of the required file types, including PDF/ZIP when selling digital files.
- Local: files remain under `PRIVATE_MEDIA_ROOT`.

The implementation uses the [AWS Python SDK](https://docs.aws.amazon.com/boto3/latest/reference/services/s3.html) and [Cloudinary authenticated upload/download APIs](https://cloudinary.com/documentation/image_upload_api_reference#private_download_url).

## Existing files and updates

Every upload records its backend and storage account. Changing the default does **not** move or delete existing files. In-progress uploads retain their original destination.

Updating a record with an uploaded file schedules that file's move to the selected default. Updating a product also schedules its uploaded images. Replacing a file uses the newly uploaded asset and retires the detached old asset. Relocation verifies the original and destination SHA-256 values, commits the new database pointer, and only then deletes the old object. A failed transfer retains the original file and queues a retry. Files still referenced by other records are retained.

Changing buckets/cloud names creates a separate account and retains the previous account for older files. Rotating keys for the same bucket/cloud updates that account only after connection verification succeeds. Credentials are encrypted in MySQL and omitted from API responses; blank credential inputs retain saved values. The optional S3 session token has an explicit removal control.

Repository assets under `frontend/public/images`, external image URLs and the database-backed branding logo are separate from uploaded media and are not migrated or deleted by this feature.

## Production

For Docker/Render build and deployment commands, scanner networking and persistent
volumes, see [DOCKER.md](DOCKER.md).

Install `requirements/production.txt` and apply migrations. ClamAV is recommended
and remains the production default. Choose one explicit mode:

```dotenv
# Recommended antivirus protection; requires a reachable scanner service.
MEDIA_SCANNER_BACKEND=clamav
CLAMAV_HOST=your-private-scanner-host
CLAMAV_PORT=3310

# Optional alternative for Local, S3 or Cloudinary: no antivirus service.
# MEDIA_SCANNER_BACKEND=none
```

With `none`, uploads retain file-size, allowed MIME/extension, file-signature,
intent/ownership and checksum checks, but no antivirus scan is performed.
The asset records `not-scanned:disabled` and a null antivirus scan timestamp.
`CLAMAV_HOST` and `CLAMAV_PORT` are ignored in this mode. Only use it as an
explicit deployment choice; it is not automatic failover when ClamAV is down.

When ClamAV is selected, uploads fail closed if it is unavailable. Django does
not start a ClamAV daemon; configure its actual private service hostname. Inside
a container `127.0.0.1` refers to that container. Redeploy API and workers after
environment edits. The legacy custom_http storage bridge still requires its
remote file verification/scanner contract; use native Local/S3/Cloudinary for
`none`. Development-only `signature` is not a production antivirus mode.

Storage encryption uses `MEDIA_STORAGE_ENCRYPTION_KEY` when set, otherwise a key derived from the stable `DJANGO_SECRET_KEY`. An optional dedicated key must be a Fernet key. Keep the selected encryption secret with database backups and do not change it without re-encrypting saved credentials. Never put storage secrets in `NEXT_PUBLIC_*` variables.

The existing `run_scheduled_jobs` batch now includes `cleanup_media_assets`, which retries interrupted relocations/deletions and cleans expired unused uploads. Run the supplied scheduled systemd timer or execute this existing batch periodically:

```sh
python manage.py run_scheduled_jobs --settings=config.settings.production
```

You can run `python manage.py cleanup_media_assets --settings=config.settings.production` independently when necessary. Real S3/Cloudinary activation requires buyer credentials; no cloud account is bundled.
