# MySQL deployment and local migration

AnimoraX maps `DB_ENGINE=django.db.backends.mysql` to its MySQL backend in
`config.db.backends.mysql`. Use MySQL 8.0.16 or newer with InnoDB. MariaDB is
not supported by this adapter. Install the backend requirements, including
`mysqlclient`, then provide DB_NAME, DB_USER, DB_PASSWORD, DB_HOST and DB_PORT
only in the backend environment. Frontend configuration is unchanged.

Create the database with `CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_cs`.
The adapter enables strict SQL mode and read-committed isolation. Conditional
unique constraints are implemented as unique functional CASE indexes, preserving
the application's default-provider, active-cart and other uniqueness rules.
The UUID-based variant combination key uses ASCII on MySQL so its full value
fits the InnoDB index limit without truncating the key.

For a new installation, run `python manage.py migrate`. For the local existing
SQLite installation, `ops/migrate_sqlite_to_mysql.py` was used against the new
`animorax` database. It backs up SQLite, imports primary keys, relationships,
password hashes and binary labels, and compares normalized serialized objects
for all models. MySQL migration history is retained from fresh migrations.
The script refuses to overwrite application data in a nonempty target.
`--verify-only` compares source and target without importing again.

Stop application writes before importing. Preserve the original SQLite file and
the generated `.bak` files for rollback. To roll back locally, stop the backend,
restore its previous SQLite DB_ENGINE/DB_NAME configuration and restart it;
new MySQL writes after migration are not copied back automatically.

Local migration used the credentials explicitly supplied by the owner. For
production installations, configure a dedicated MySQL user in the backend
environment. Do not publish the local `.env` or database backups.

The existing database backup/restore management commands support SQLite and
PostgreSQL, not MySQL. For MySQL use the server's normal logical backup tools;
do not assume those management commands cover this new engine.
