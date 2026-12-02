import hashlib
import json
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.common.mysql_backup import client_options, database_config, run_client


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(path, engine):
    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "engine": engine,
        "file": path.name,
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
    }
    target = path.with_suffix(path.suffix + ".json")
    with target.open("x", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    return target


class Command(BaseCommand):
    help = "Create a consistent MySQL SQL dump and SHA-256 manifest."

    def add_arguments(self, parser):
        parser.add_argument("--output", required=True)

    def handle(self, *args, **options):
        config = database_config()
        output = Path(options["output"]).resolve()
        if output.exists() or output.with_suffix(output.suffix + ".json").exists():
            raise CommandError("Choose a new filename; existing backups are preserved.")
        output.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix=".mysql-dump-", dir=output.parent)
        temporary = Path(name)
        try:
            with (
                os.fdopen(descriptor, "wb") as destination,
                client_options(config) as defaults,
            ):
                run_client(
                    os.getenv("MYSQLDUMP_BINARY", "mysqldump"),
                    defaults,
                    [
                        "--single-transaction",
                        "--quick",
                        "--hex-blob",
                        "--routines",
                        "--triggers",
                        "--events",
                        "--no-tablespaces",
                        "--set-gtid-purged=OFF",
                        "--column-statistics=0",
                        "--default-character-set=utf8mb4",
                        "--comments",
                        "--dump-date",
                        "--skip-add-drop-table",
                        str(config["NAME"]),
                    ],
                    destination=destination,
                )
            with output.open("xb") as destination, temporary.open("rb") as source:
                shutil.copyfileobj(source, destination)
            manifest = write_manifest(output, config["ENGINE"])
        finally:
            temporary.unlink(missing_ok=True)
        self.stdout.write(
            self.style.SUCCESS(f"Backup created: {output} (manifest: {manifest})")
        )
