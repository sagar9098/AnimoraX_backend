import json
import sqlite3
import subprocess
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from .backup_database import sha256_file


class Command(BaseCommand):
    help = "Verify a database backup manifest and database/archive integrity."

    def add_arguments(self, parser):
        parser.add_argument("--backup", required=True)

    def handle(self, *args, **options):
        backup = Path(options["backup"]).resolve()
        manifest_path = backup.with_suffix(backup.suffix + ".json")
        if not backup.is_file() or not manifest_path.is_file():
            raise CommandError("Backup and manifest files are required.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("file") != backup.name:
            raise CommandError("Backup manifest filename does not match.")
        if manifest.get("size") != backup.stat().st_size:
            raise CommandError("Backup size does not match its manifest.")
        if manifest.get("sha256") != sha256_file(backup):
            raise CommandError("Backup checksum does not match its manifest.")
        engine = manifest.get("engine")
        if engine == "django.db.backends.sqlite3":
            with sqlite3.connect(f"file:{backup}?mode=ro", uri=True) as database:
                result = database.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise CommandError(f"SQLite integrity check failed: {result}")
        elif engine == "django.db.backends.postgresql":
            try:
                subprocess.run(
                    ["pg_restore", "--list", str(backup)],
                    check=True,
                    capture_output=True,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                raise CommandError("pg_restore could not read the archive.") from error
        else:
            raise CommandError("Backup manifest uses an unsupported database engine.")
        self.stdout.write(self.style.SUCCESS(f"Backup verified: {backup}"))
