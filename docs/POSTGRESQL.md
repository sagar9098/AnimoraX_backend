# PostgreSQL setup

The ecommerce backend supports buyer-selected MySQL or PostgreSQL. It uses
Django's native PostgreSQL backend and Psycopg 3. MySQL keeps its existing
conditional-uniqueness compatibility backend; SQLite and MariaDB stay unsupported.

## Fresh PostgreSQL installation

Use PostgreSQL 14+ with UTF-8, preferably a currently maintained server release.
Create an empty application database owned by a dedicated database role. Use
the default public schema and give the role permission to create application
tables, indexes and sequences. Database credentials stay in backend secrets.

Install the backend requirements and select one configuration method:

```dotenv
# Separate values; DATABASE_URL must be blank with this method.
DATABASE_URL=
DB_ENGINE=django.db.backends.postgresql
DB_HOST=127.0.0.1
DB_PORT=5432
DB_NAME=store
DB_USER=store_owner
DB_PASSWORD=YOUR_PRIVATE_PASSWORD
DB_SSLMODE=
```

Or set the hosting provider's complete URL:

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE?sslmode=require
```

The URL overrides the DB_* connection values, including the engine. Encode
special characters in URL credentials. `DB_SSLMODE` is a PostgreSQL-only fallback
when the URL does not specify sslmode. Use the provider's TLS requirements;
verify-full requires trusted certificates and a matching hostname. For local
PostgreSQL, leave DB_SSLMODE blank unless TLS is configured.

```sh
python -m pip install -r requirements/production.txt
python manage.py migrate --settings=config.settings.production
python manage.py prepare_installation --settings=config.settings.production
```

Configure the remaining production secrets/hosts/Redis/scanner values first.
Open the frontend /install with the generated private setup key, finish setup,
then sign in and activate the purchase normally. The installer checks PostgreSQL
version/UTF-8/migrations. Its connection-owned advisory lock serializes first
setup; use a direct connection or session pooling, not transaction pooling, for
setup and database export/restore operations. Normal business changes continue
to use atomic transactions and row locks. Nullable related rows are excluded
from PostgreSQL FOR UPDATE locking; services lock mutable stock/payment rows
through their existing explicit queries.

## Backup and restore

Install pg_dump and psql on the backend server. pg_dump must support the source
server's major version; select appropriate client packages for your host.
Set PG_DUMP_BINARY and PSQL_BINARY when tools are not on PATH. Standard Windows
PostgreSQL installation directories are detected. The supplied Docker backend
also installs PostgreSQL client tools; choose a matching client release if the
database is newer than the distribution's client.

```sh
python manage.py backup_database --output private_backups/store.sql
python manage.py verify_database_backup --backup private_backups/store.sql
python manage.py restore_database --backup private_backups/store.sql --target store_restore --confirm RESTORE
```

The CLI creates a native public-schema SQL dump and checksum manifest. A private,
temporary pgpass file provides credentials; passwords are not command arguments.
TLS settings are passed to native clients. psql ignores startup configuration,
stops on SQL errors and restores inside one transaction. Only a separate,
existing empty non-system database is accepted as a restore target.

The admin Database API also selects pg_dump/psql, signs archives, checks integrity,
encryption context, schema/migrations and ownership, and verifies before import.
MySQL and PostgreSQL backup formats are intentionally separate; SQL dumps cannot
be imported across engines. Uploads/cloud files need a separate backup.

## Choosing MySQL instead or moving an existing store

Keep DATABASE_URL blank, set DB_ENGINE=mysql (or django.db.backends.mysql),
DB_PORT=3306 and the corresponding database credentials. The default database
remains MySQL. The existing local MySQL data/configuration is not changed by
adding PostgreSQL support.

For an existing store, changing environment values does not transfer data.
Keep the source intact and plan a separate data conversion with stable IDs,
encryption keys, related records, sequences and reconciliation before switching
traffic. Run migrations normally for either engine; do not edit historical
migrations or feed one engine's native SQL dump into another engine.

Current checks cover configuration branches, native client construction and
PostgreSQL query compilation. A live PostgreSQL migration/restore check requires
a reachable PostgreSQL service and matching native tools on the deployment host.
