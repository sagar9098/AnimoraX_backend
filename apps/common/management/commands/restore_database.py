import json
import os
import sqlite3
import subprocess
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from .verify_database_backup import Command as VerifyCommand


class Command(BaseCommand):
    help = "Restore a verified backup to an explicitly named target."

    def add_arguments(self, parser):
        parser.add_argument("--backup", required=True)
        parser.add_argument("--target", required=True)
        parser.add_argument("--confirm", required=True)

    def handle(self, *args, **options):
        if options["confirm"] != "RESTORE":
            raise CommandError("Pass --confirm RESTORE to authorize restoration.")
        backup = Path(options["backup"]).resolve()
        VerifyCommand().handle(backup=str(backup))
        manifest = json.loads(
            backup.with_suffix(backup.suffix + ".json").read_text(encoding="utf-8")
        )
        engine = manifest["engine"]
        if engine == "django.db.backends.sqlite3":
            target = Path(options["target"]).resolve()
            if target.exists():
                raise CommandError("The SQLite restore target must not already exist.")
            target.parent.mkdir(parents=True, exist_ok=True)
            with (
                sqlite3.connect(f"file:{backup}?mode=ro", uri=True) as source,
                sqlite3.connect(target) as destination,
            ):
                source.backup(destination)
        elif engine == "django.db.backends.postgresql":
            environment = os.environ.copy()
            try:
                subprocess.run(
                    [
                        "pg_restore",
                        "--exit-on-error",
                        "--no-owner",
                        "--no-privileges",
                        "--dbname",
                        options["target"],
                        str(backup),
                    ],
                    check=True,
                    env=environment,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                raise CommandError("pg_restore failed.") from error
        else:
            raise CommandError("Unsupported backup engine.")
        self.stdout.write(
            self.style.SUCCESS(
                f"Backup restored to explicit target: {options['target']}"
            )
        )
