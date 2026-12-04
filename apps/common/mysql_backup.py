"""Native MySQL backups; credentials never appear in process arguments."""

import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connections

MYSQL_ENGINES = {"django.db.backends.mysql", "config.db.backends.mysql"}


def database_config():
    config = settings.DATABASES["default"]
    if config["ENGINE"] not in MYSQL_ENGINES:
        raise CommandError("Database backup and restore require MySQL.")
    return config


def option_value(value):
    return (
        '"'
        + str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        + '"'
    )


@contextmanager
def client_options(config):
    descriptor, name = tempfile.mkstemp(prefix="animorax-mysql-", suffix=".cnf")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("[client]\n")
            values = {
                "user": config.get("USER", ""),
                "password": config.get("PASSWORD", ""),
                "host": config.get("HOST") or "localhost",
                "port": config.get("PORT") or "3306",
            }
            ssl = config.get("OPTIONS", {}).get("ssl", {})
            for field in ("ca", "cert", "key"):
                if ssl.get(field):
                    values[f"ssl-{field}"] = ssl[field]
            for key, value in values.items():
                handle.write(f"{key}={option_value(value)}\n")
        yield name
    finally:
        Path(name).unlink(missing_ok=True)


def run_client(
    binary, options, arguments, *, source=None, destination=None, timeout=None
):
    try:
        subprocess.run(
            [binary, f"--defaults-extra-file={options}", *arguments],
            stdin=source,
            stdout=destination if destination is not None else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=True,
            timeout=timeout,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise CommandError(
            "MySQL client operation failed. Check the native client installation, "
            "server permissions and backend connection configuration."
        ) from error


def verify_mysql_backup(backup, sha256_file):
    manifest_path = backup.with_suffix(backup.suffix + ".json")
    if not backup.is_file() or not manifest_path.is_file():
        raise CommandError("Backup and manifest files are required.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise CommandError("The backup manifest cannot be read.") from error
    if not isinstance(manifest, dict) or manifest.get("engine") not in MYSQL_ENGINES:
        raise CommandError("A MySQL backup manifest is required.")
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
    if b"MySQL dump" not in header or b"-- Dump completed on" not in footer:
        raise CommandError("The SQL file is not a completed native MySQL dump.")
    return manifest


def validate_restore_target(target):
    config = database_config()
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", target):
        raise CommandError("Use a MySQL database name, not a URL or SQL expression.")
    if target.casefold() == str(config["NAME"]).casefold():
        raise CommandError(
            "Restore into a separate empty database, not the live database."
        )
    if target.casefold() in {
        "mysql",
        "sys",
        "information_schema",
        "performance_schema",
    }:
        raise CommandError("System databases cannot be restore targets.")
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
