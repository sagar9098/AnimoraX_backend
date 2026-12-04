"""Authenticated native database archives. Imports never overwrite the live DB."""

import hashlib
import hmac
import json
import tempfile
import uuid
import zipfile
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone

from .database_backup import (
    client_options,
    database_config,
    dump_arguments,
    dump_tool,
    is_postgres,
    native_binary,
    restore_arguments,
    restore_tool,
    run_client,
    validate_restore_target,
    verify_database_backup,
)
from .db_locks import advisory_lock
from .management.commands.backup_database import sha256_file
from .models import DatabaseArchive

FORMAT = "animorax-mysql-backup"


def backup_root():
    root = Path(settings.DATABASE_BACKUP_ROOT).resolve()
    for public in (
        settings.MEDIA_ROOT,
        settings.STATIC_ROOT,
        settings.BASE_DIR.parent / "frontend/public",
    ):
        if root == Path(public).resolve() or Path(public).resolve() in root.parents:
            raise CommandError(
                "Database backups must be outside public file directories."
            )
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def archive_directory(archive_id):
    root = backup_root()
    path = (root / uuid.UUID(str(archive_id)).hex).resolve()
    if path.parent != root:
        raise CommandError("Invalid backup location.")
    return path


def package_path(archive_id):
    return archive_directory(archive_id) / "backup.zip"


def archive_format():
    return "animorax-postgresql-backup" if is_postgres(database_config()) else FORMAT


def schema_metadata(database=connection):
    with database.cursor() as cursor:
        if database.vendor == "postgresql":
            cursor.execute("SELECT current_schema()")
            if cursor.fetchone()[0] != "public":
                raise CommandError(
                    "Native PostgreSQL archives require the public application schema."
                )
            cursor.execute(
                "SELECT table_name, column_name, data_type, is_nullable, "
                "column_default, udt_name "
                "FROM information_schema.columns WHERE table_schema='public' "
                "ORDER BY table_name, ordinal_position"
            )
            columns = cursor.fetchall()
            cursor.execute("SELECT app, name FROM django_migrations ORDER BY app, name")
            migrations = cursor.fetchall()
            cursor.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' AND table_type='BASE TABLE' "
                "ORDER BY table_name"
            )
            tables = [row[0] for row in cursor.fetchall()]
            signature = hashlib.sha256(
                json.dumps(
                    [columns, migrations], default=str, separators=(",", ":")
                ).encode()
            ).hexdigest()
            return {
                "schema_sha256": signature,
                "table_count": len(tables),
                "tables": tables,
            }
        cursor.execute(
            "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, "
            "COLUMN_DEFAULT, EXTRA FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME, ORDINAL_POSITION",
            [database.settings_dict["NAME"]],
        )
        columns = cursor.fetchall()
        cursor.execute("SELECT app, name FROM django_migrations ORDER BY app, name")
        migrations = cursor.fetchall()
        cursor.execute(
            "SELECT TABLE_NAME, ENGINE FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME",
            [database.settings_dict["NAME"]],
        )
        tables = cursor.fetchall()
    if any(str(engine).lower() != "innodb" for _, engine in tables):
        raise CommandError("All tables must use InnoDB for a consistent backup.")
    signature = hashlib.sha256(
        json.dumps([columns, migrations], default=str, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "schema_sha256": signature,
        "table_count": len(tables),
        "tables": [table for table, _ in tables],
    }


def encryption_context():
    return hashlib.sha256(
        (settings.SECRET_KEY + ":" + settings.MEDIA_STORAGE_ENCRYPTION_KEY).encode()
    ).hexdigest()


def _signature(manifest):
    key = (settings.DATABASE_BACKUP_SIGNING_KEY or settings.SECRET_KEY).encode()
    value = {name: item for name, item in manifest.items() if name != "signature"}
    return hmac.new(
        key,
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
        hashlib.sha256,
    ).hexdigest()


@contextmanager
def database_lock(name):
    key = "ax-db-" + hashlib.sha256(name.encode()).hexdigest()[:48]
    with advisory_lock(key) as acquired:
        if not acquired:
            raise CommandError(
                "Another database operation is already running. Try again shortly."
            )
        yield


def verify_package(package, staging):
    try:
        with zipfile.ZipFile(package) as archive:
            if sorted(archive.namelist()) != ["database.sql", "manifest.json"]:
                raise CommandError(
                    "Use an unchanged export ZIP containing "
                    "database.sql and manifest.json."
                )
            sql_info, info = (
                archive.getinfo("database.sql"),
                archive.getinfo("manifest.json"),
            )
            if (
                sql_info.file_size > settings.DATABASE_BACKUP_MAX_BYTES
                or info.file_size > 128 * 1024
            ):
                raise CommandError("The archive exceeds the configured backup limit.")
            for item in (sql_info, info):
                if item.flag_bits & 1 or item.compress_type not in {
                    zipfile.ZIP_STORED,
                    zipfile.ZIP_DEFLATED,
                }:
                    raise CommandError(
                        "Encrypted or unsupported ZIP files cannot be imported."
                    )
            with archive.open(info) as source:
                manifest = json.loads(source.read(128 * 1024 + 1))
            if (
                not isinstance(manifest, dict)
                or manifest.get("format") != archive_format()
                or manifest.get("version") != 1
            ):
                raise CommandError("This is not a supported AnimoraX database export.")
            if not isinstance(
                manifest.get("signature"), str
            ) or not hmac.compare_digest(manifest["signature"], _signature(manifest)):
                raise CommandError(
                    "Backup authenticity verification failed. "
                    "Use the original backup signing key."
                )
            if manifest.get("encryption_context") != encryption_context():
                raise CommandError(
                    "The backup's application encryption keys "
                    "do not match this installation."
                )
            if manifest.get("schema_sha256") != schema_metadata()["schema_sha256"]:
                raise CommandError(
                    "The backup schema/migrations do not match this installation. "
                    "Use matching code and migrations."
                )
            sql = Path(staging) / "database.sql"
            total = 0
            with archive.open(sql_info) as source, sql.open("xb") as target:
                while chunk := source.read(1024 * 1024):
                    total += len(chunk)
                    if total > settings.DATABASE_BACKUP_MAX_BYTES:
                        raise CommandError(
                            "The uncompressed backup exceeds the configured limit."
                        )
                    target.write(chunk)
            sql.with_suffix(".sql.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            verify_database_backup(sql, sha256_file)
            return manifest, sql
    except (zipfile.BadZipFile, ValueError, KeyError, RuntimeError, OSError) as error:
        raise CommandError("The backup archive is invalid or incomplete.") from error


def create_export(owner):
    config = database_config()
    record = DatabaseArchive(
        id=uuid.uuid4(),
        owner=owner,
        status="exported",
        expires_at=timezone.now() + timedelta(days=1),
    )
    directory = archive_directory(record.pk)
    directory.mkdir(mode=0o700)
    try:
        with (
            database_lock("export:" + config["NAME"]),
            tempfile.TemporaryDirectory(dir=backup_root()) as staging,
        ):
            metadata = schema_metadata()
            sql = Path(staging) / "database.sql"
            with client_options(config) as defaults, sql.open("xb") as destination:
                run_client(
                    native_binary(dump_tool(config)),
                    defaults,
                    dump_arguments(config, tables=metadata["tables"], web=True),
                    destination=destination,
                    timeout=settings.DATABASE_BACKUP_TIMEOUT_SECONDS,
                )
            if sql.stat().st_size > settings.DATABASE_BACKUP_MAX_BYTES:
                raise CommandError(
                    "The backup exceeds DATABASE_BACKUP_MAX_BYTES. "
                    "Use the command-line backup for larger databases."
                )
            if schema_metadata()["schema_sha256"] != metadata["schema_sha256"]:
                raise CommandError(
                    "The schema changed during export. Retry after migrations finish."
                )
            manifest = {
                "format": archive_format(),
                "version": 1,
                "engine": config["ENGINE"],
                "source_database": config["NAME"],
                "created_at": timezone.now().isoformat(),
                "file": "database.sql",
                "size": sql.stat().st_size,
                "sha256": sha256_file(sql),
                "schema_sha256": metadata["schema_sha256"],
                "table_count": metadata["table_count"],
                "encryption_context": encryption_context(),
            }
            manifest["signature"] = _signature(manifest)
            with zipfile.ZipFile(
                package_path(record.pk), "x", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                archive.write(sql, "database.sql")
                archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            record.manifest = manifest
            record.package_sha256 = sha256_file(package_path(record.pk))
            record.save(force_insert=True)
        return record
    except Exception:
        package_path(record.pk).unlink(missing_ok=True)
        directory.rmdir()
        raise


def stage_import(owner, upload):
    if (
        upload.size > settings.DATABASE_BACKUP_MAX_BYTES
        or not upload.name.lower().endswith(".zip")
    ):
        raise CommandError(
            "Choose an AnimoraX export ZIP within the configured size limit."
        )
    record = DatabaseArchive(
        id=uuid.uuid4(),
        owner=owner,
        status="verified",
        expires_at=timezone.now() + timedelta(minutes=30),
    )
    directory = archive_directory(record.pk)
    directory.mkdir(mode=0o700)
    try:
        with package_path(record.pk).open("xb") as destination:
            size = 0
            for chunk in upload.chunks():
                size += len(chunk)
                if size > settings.DATABASE_BACKUP_MAX_BYTES:
                    raise CommandError(
                        "The uploaded archive exceeds the configured size limit."
                    )
                destination.write(chunk)
        with tempfile.TemporaryDirectory(dir=backup_root()) as staging:
            manifest, _ = verify_package(package_path(record.pk), staging)
        record.manifest = manifest
        record.package_sha256 = sha256_file(package_path(record.pk))
        record.save(force_insert=True)
        return record
    except Exception:
        package_path(record.pk).unlink(missing_ok=True)
        directory.rmdir()
        raise


def restore_verified(record, target):
    with database_lock("restore:" + target.casefold()):
        config = validate_restore_target(target)
        if record.expires_at <= timezone.now() or record.status != "verified":
            raise CommandError(
                "Verification expired or was already used. Verify the archive again."
            )
        if sha256_file(package_path(record.pk)) != record.package_sha256:
            raise CommandError("The staged backup changed. Import was refused.")
        with tempfile.TemporaryDirectory(dir=backup_root()) as staging:
            manifest, sql = verify_package(package_path(record.pk), staging)
            if not DatabaseArchive.objects.filter(
                pk=record.pk, status="verified", expires_at__gt=timezone.now()
            ).update(status="restoring", target_database=target):
                raise CommandError("This verified import was already claimed.")
            try:
                with client_options(config) as defaults, sql.open("rb") as source:
                    run_client(
                        native_binary(restore_tool(config)),
                        defaults,
                        restore_arguments(config, target, web=True),
                        source=source,
                        timeout=settings.DATABASE_BACKUP_TIMEOUT_SECONDS,
                    )
                probe = connection.copy(alias="admin_database_restore")
                probe.settings_dict = {**probe.settings_dict, "NAME": target}
                try:
                    if (
                        schema_metadata(probe)["schema_sha256"]
                        != manifest["schema_sha256"]
                    ):
                        raise CommandError(
                            "The imported schema does not match the verified backup."
                        )
                    probe.check_constraints()
                finally:
                    probe.close()
            except Exception:
                DatabaseArchive.objects.filter(pk=record.pk).update(status="failed")
                raise
            DatabaseArchive.objects.filter(pk=record.pk).update(status="restored")
    record.refresh_from_db()
    return record


def cleanup_expired_archives():
    removed = 0
    DatabaseArchive.objects.filter(
        status="restoring",
        expires_at__lt=timezone.now()
        - timedelta(seconds=settings.DATABASE_BACKUP_TIMEOUT_SECONDS + 60),
    ).update(status="failed")
    for record in DatabaseArchive.objects.filter(expires_at__lt=timezone.now()).exclude(
        status="restoring"
    ):
        package_path(record.pk).unlink(missing_ok=True)
        directory = archive_directory(record.pk)
        if directory.exists():
            directory.rmdir()
        record.delete()
        removed += 1
    return removed
