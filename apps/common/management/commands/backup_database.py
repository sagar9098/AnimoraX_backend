import hashlib
import json
import os
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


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
    manifest_path = path.with_suffix(path.suffix + ".json")
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


class Command(BaseCommand):
    help = "Create a consistent database backup and SHA-256 manifest."

    def add_arguments(self, parser):
        parser.add_argument("--output", required=True)

    def handle(self, *args, **options):
        output = Path(options["output"]).resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        database = settings.DATABASES["default"]
        engine = database["ENGINE"]
        if engine == "django.db.backends.sqlite3":
            source_path = Path(database["NAME"]).resolve()
            if output == source_path:
                raise CommandError("Backup output must differ from the live database.")
            with (
                sqlite3.connect(source_path) as source,
                sqlite3.connect(output) as target,
            ):
                source.backup(target)
        elif engine == "django.db.backends.postgresql":
            command = [
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                "--file",
                str(output),
                "--host",
                str(database.get("HOST", "")),
                "--port",
                str(database.get("PORT", "5432")),
                "--username",
                str(database.get("USER", "")),
                str(database["NAME"]),
            ]
            environment = os.environ.copy()
            environment["PGPASSWORD"] = str(database.get("PASSWORD", ""))
            try:
                subprocess.run(command, check=True, env=environment)
            except (OSError, subprocess.CalledProcessError) as error:
                raise CommandError("pg_dump failed.") from error
        else:
            raise CommandError(f"Unsupported database engine: {engine}")
        manifest = write_manifest(output, engine)
        self.stdout.write(
            self.style.SUCCESS(f"Backup created: {output} (manifest: {manifest})")
        )
