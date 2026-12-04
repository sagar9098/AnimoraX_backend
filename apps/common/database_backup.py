"""Native MySQL/PostgreSQL backup tools without passwords in process arguments."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connections

from . import mysql_backup

POSTGRES_ENGINE = "django.db.backends.postgresql"


def database_config():
    config = settings.DATABASES["default"]
    if config["ENGINE"] not in mysql_backup.MYSQL_ENGINES | {POSTGRES_ENGINE}:
        raise CommandError("Database tools require MySQL or PostgreSQL.")
    return config


def is_postgres(config):
    return config["ENGINE"] == POSTGRES_ENGINE


def dump_tool(config):
    return "pg_dump" if is_postgres(config) else "mysqldump"


def restore_tool(config):
    return "psql" if is_postgres(config) else "mysql"


def native_binary(name):
    variables = {
        "mysqldump": "MYSQLDUMP_BINARY",
        "mysql": "MYSQL_BINARY",
        "pg_dump": "PG_DUMP_BINARY",
        "psql": "PSQL_BINARY",
    }
    variable = variables[name]
    configured = os.getenv(variable)
    found = shutil.which(configured or name)
    if found:
        return found
    if not configured and os.name == "nt":
        directory = Path(os.getenv("ProgramFiles", "C:/Program Files"))
        pattern = (
            f"PostgreSQL/*/bin/{name}.exe"
            if name in {"pg_dump", "psql"}
            else f"MySQL/MySQL Server */bin/{name}.exe"
        )
        candidates = list(directory.glob(pattern))
        if candidates:
            return str(
                max(
                    candidates,
                    key=lambda p: tuple(
                        int(n) for n in re.findall(r"\d+", str(p.parent.parent.name))
                    ),
                )
            )
    raise CommandError(f"Install the native database client and configure {variable}.")


@dataclass
class PostgresOptions:
    environment: dict


def _pgpass(value):
    value = str(value)
    if "\n" in value or "\r" in value:
        raise CommandError("PostgreSQL client credentials cannot contain line breaks.")
    return value.replace("\\", "\\\\").replace(":", "\\:")


@contextmanager
def client_options(config):
    if not is_postgres(config):
        with mysql_backup.client_options(config) as options:
            yield options
        return
    descriptor, filename = tempfile.mkstemp(prefix="database-pgpass-", suffix=".conf")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(
                ":".join(
                    (
                        _pgpass(config.get("HOST") or "localhost"),
                        _pgpass(config.get("PORT") or "5432"),
                        "*",
                        _pgpass(config.get("USER", "")),
                        _pgpass(config.get("PASSWORD", "")),
                    )
                )
                + "\n"
            )
        environment = os.environ.copy()
        for key in ("PGPASSWORD", "PGSERVICE", "PGSERVICEFILE"):
            environment.pop(key, None)
        environment.update(
            PGPASSFILE=filename,
            PGHOST=config.get("HOST") or "localhost",
            PGPORT=str(config.get("PORT") or "5432"),
            PGUSER=config.get("USER", ""),
            PGCONNECT_TIMEOUT="10",
            PGCLIENTENCODING="UTF8",
        )
        for option, variable in {
            "sslmode": "PGSSLMODE",
            "sslrootcert": "PGSSLROOTCERT",
            "sslcert": "PGSSLCERT",
            "sslkey": "PGSSLKEY",
        }.items():
            value = config.get("OPTIONS", {}).get(option)
            if value:
                environment[variable] = str(value)
        yield PostgresOptions(environment)
    finally:
        Path(filename).unlink(missing_ok=True)


def run_client(
    binary, options, arguments, *, source=None, destination=None, timeout=None
):
    if not isinstance(options, PostgresOptions):
        return mysql_backup.run_client(
            binary,
            options,
            arguments,
            source=source,
            destination=destination,
            timeout=timeout,
        )
    try:
        subprocess.run(
            [binary, *arguments],
            stdin=source,
            stdout=destination if destination is not None else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=options.environment,
            check=True,
            timeout=timeout,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise CommandError(
            "PostgreSQL client operation failed. Check the native client version, "
            "permissions and database connection configuration."
        ) from error


def dump_arguments(config, *, tables=(), web=False):
    if is_postgres(config):
        return [
            "--format=plain",
            "--no-owner",
            "--no-acl",
            "--no-password",
            "--schema=public",
            "--dbname=" + str(config["NAME"]),
        ]
    return [
        "--single-transaction",
        "--quick",
        "--hex-blob",
        *(
            ["--skip-routines", "--skip-triggers", "--skip-events"]
            if web
            else ["--routines", "--triggers", "--events"]
        ),
        "--no-tablespaces",
        "--set-gtid-purged=OFF",
        "--column-statistics=0",
        "--default-character-set=utf8mb4",
        "--comments",
        "--dump-date",
        "--skip-add-drop-table",
        *(["--skip-add-locks"] if web else []),
        str(config["NAME"]),
        *tables,
    ]


def restore_arguments(config, target, *, web=False):
    if is_postgres(config):
        return [
            "--no-psqlrc",
            "--no-password",
            "--set=ON_ERROR_STOP=1",
            "--single-transaction",
            "--dbname=" + target,
        ]
    return [
        "--binary-mode",
        *(["--local-infile=0"] if web else []),
        "--default-character-set=utf8mb4",
        target,
    ]


def verify_database_backup(backup, sha256_file):
    config = database_config()
    if not is_postgres(config):
        return mysql_backup.verify_mysql_backup(backup, sha256_file)
    manifest_path = backup.with_suffix(backup.suffix + ".json")
    if not backup.is_file() or not manifest_path.is_file():
        raise CommandError("Backup and manifest files are required.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise CommandError("The backup manifest cannot be read.") from error
    if not isinstance(manifest, dict) or manifest.get("engine") != POSTGRES_ENGINE:
        raise CommandError(
            "A PostgreSQL backup manifest is required; "
            "cross-engine SQL imports are not supported."
        )
    if (
        manifest.get("file") != backup.name
        or manifest.get("size") != backup.stat().st_size
        or manifest.get("sha256") != sha256_file(backup)
    ):
        raise CommandError("Backup filename, size or checksum does not match.")
    with backup.open("rb") as handle:
        header = handle.read(4096)
        handle.seek(max(0, backup.stat().st_size - 4096))
        footer = handle.read()
    if (
        b"-- PostgreSQL database dump" not in header
        or b"-- PostgreSQL database dump complete" not in footer
    ):
        raise CommandError("The SQL file is not a completed native PostgreSQL dump.")
    return manifest


def validate_restore_target(target):
    config = database_config()
    if not is_postgres(config):
        return mysql_backup.validate_restore_target(target)
    if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,63}", target):
        raise CommandError(
            "Use a PostgreSQL database name of at most 63 ASCII letters, "
            "numbers or underscores."
        )
    if target.casefold() == str(config["NAME"]).casefold() or target.casefold() in {
        "postgres",
        "template0",
        "template1",
    }:
        raise CommandError(
            "Restore into a separate empty application database, "
            "never the live or system database."
        )
    probe = connections["default"].copy(alias="backup_restore_target")
    probe.settings_dict = {**probe.settings_dict, "NAME": target}
    try:
        with probe.cursor() as cursor:
            if probe.introspection.table_names(cursor, include_views=True):
                raise CommandError(
                    "The restore target must be an existing empty database."
                )
    except CommandError:
        raise
    except Exception as error:
        raise CommandError(
            "Create an empty target database and grant this user access first."
        ) from error
    finally:
        probe.close()
    return config
