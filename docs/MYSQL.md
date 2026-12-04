# MySQL setup and backup

AnimoraX supports MySQL 8.0.16+ with InnoDB and optional [PostgreSQL](POSTGRESQL.md).
MariaDB and SQLite are not supported. Set DB_ENGINE=django.db.backends.mysql and configure DB_NAME,
DB_USER, DB_PASSWORD, DB_HOST and DB_PORT in the backend environment only.
Create the database with utf8mb4 and utf8mb4_0900_as_cs collation, then run
`python manage.py migrate`. Existing migration files remain the schema source.

## Native backup and guarded restore

Install the MySQL 8 client tools and put `mysqldump` and `mysql` on PATH, or set
MYSQLDUMP_BINARY and MYSQL_BINARY to their executable paths. The backend database
user needs dump privileges for tables, routines, triggers and events. Avoid schema
changes while the single-transaction dump runs.

```
python manage.py backup_database --output private_media/backups/store.sql
python manage.py verify_database_backup --backup private_media/backups/store.sql
python manage.py restore_database --backup private_media/backups/store.sql --target animorax_restore --confirm RESTORE
```

Existing backup files are never overwritten. Credentials are passed through a
temporary private client option file and removed afterwards. Verification checks
the manifest, byte count, SHA-256 and completed native-dump markers; it does not
perform a restore drill or prove application correctness.

Create the restore target first and grant the configured database user access.
Restore only accepts a separate empty MySQL database on the configured server;
it refuses the current live database and system databases. After reviewing a
restored database, change backend DB_NAME deliberately to use it. A failed SQL
import can leave a partially populated target; choose a new empty target before
retrying. Never publish SQL backups, credential files or the backend environment.
