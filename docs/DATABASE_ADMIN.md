# Admin database export and import

Open **Admin → Database** (`/admin/database`). These endpoints require a super administrator; database export and restore also require that administrator's current password. Read-only demo mode blocks exports and imports, including backup downloads.

## Export

Create an export, then download the ZIP. The backend uses `mysqldump --single-transaction` for MySQL/InnoDB or `pg_dump` for PostgreSQL. The ZIP contains `database.sql` plus a signed manifest with SHA-256 checksum, schema/migration fingerprint, engine and creation time. MySQL web exports exclude stored programs, events and triggers; PostgreSQL exports use the public application schema.

Backups contain customer data, password hashes and encrypted configuration. They are stored under `DATABASE_BACKUP_ROOT` (default `backend/private_backups`) outside public media/static directories, are owner-scoped, and expire after one day. This directory is ignored by Git. The existing scheduled cleanup removes expired artifacts.

Uploaded files and remote storage objects are not inside a database export. Back up `private_media` and cloud buckets separately. The branding logo is stored in the database and is included.

## Verify and import

1. Create a **separate empty database using the selected engine** and grant the application database user access. The current database and system databases are rejected as targets.
2. Upload an unchanged ZIP exported by this installation and enter the target database.
3. Verification checks ZIP members and size, HMAC authenticity, engine, completed native-dump markers, SQL checksum, encryption-key context, schema/migration compatibility, and an empty target. Invalid backups are rejected before SQL import.
4. After verification, enter the current administrator password and type `RESTORE target_database`. The import rechecks the staged archive and destination, and claims the verification once before running the native database client (MySQL: client commands/local infile loading disabled; PostgreSQL: no psqlrc, ON_ERROR_STOP and one restore transaction).
5. The imported schema and foreign keys are checked in the target. The website continues using its current database. Switching the website to the restored database is a separate deployment/configuration action.

Verified uploads expire after 30 minutes. A failed or timed-out restore is marked failed; the target may contain a partial import and must be cleared/recreated by the operator before retrying. The web interface never drops an existing database. Target-specific database advisory locks prevent two restores from this application using the same destination simultaneously.

Only signed exports are accepted by the web importer. Arbitrary SQL files, unsigned legacy CLI dumps and backups made with other signing keys are refused. For disaster recovery on another server, restore the same application/encryption secrets and matching code/migrations before using this workflow. Keep these secrets securely with backups.

## Configuration

- `MYSQL_BINARY`, `MYSQLDUMP_BINARY`: optional native client paths; otherwise use PATH. Standard Windows MySQL Server installations are detected automatically.
- `DATABASE_BACKUP_ROOT`: private writable backup directory.
- `DATABASE_BACKUP_SIGNING_KEY`: optional dedicated secret; defaults to the stable Django secret. Keep it unchanged for existing archives.
- `DATABASE_BACKUP_MAX_BYTES`: maximum ZIP upload and uncompressed SQL size; default 134217728 (128 MiB). Set the same limit in the frontend server environment. Larger installations can use the existing CLI backup/restore commands.
- `DATABASE_BACKUP_TIMEOUT_SECONDS`: native database operation timeout; default 300 seconds. Configure the reverse proxy's body-size and request timeouts to suit the chosen backup limit.

The frontend request proxy bounds archive uploads and streams database downloads. No database password is exposed to Next.js, shell arguments, manifests or API responses. MySQL credentials use the existing temporary native-client options file.

Environment variables use plain names: `APP_VERSION` for the backend release, `API_URL` and `APP_ORIGIN` for Next.js, `COOKIE_SECURE`/`COOKIE_SAMESITE`/`COOKIE_DOMAIN` for session cookies, and `TRUST_PROXY_IP_HEADERS`/`DEV_ORIGINS` for trusted ingress and local development.

PostgreSQL uses `PG_DUMP_BINARY` and `PSQL_BINARY` for optional client paths, a private temporary pgpass file, and the matching backend TLS settings. SQL archives must match the selected engine; cross-engine SQL imports are rejected. See [POSTGRESQL.md](POSTGRESQL.md).
