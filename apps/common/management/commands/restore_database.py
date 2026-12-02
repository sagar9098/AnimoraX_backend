import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.common.mysql_backup import (
    client_options,
    run_client,
    validate_restore_target,
    verify_mysql_backup,
)

from .backup_database import sha256_file


class Command(BaseCommand):
    help = "Restore a verified MySQL dump into a separate existing empty database."

    def add_arguments(self, parser):
        parser.add_argument("--backup", required=True)
        parser.add_argument("--target", required=True)
        parser.add_argument("--confirm", required=True)

    def handle(self, *args, **options):
        if options["confirm"] != "RESTORE":
            raise CommandError("Pass --confirm RESTORE to authorize restoration.")
        backup = Path(options["backup"]).resolve()
        verify_mysql_backup(backup, sha256_file)
        config = validate_restore_target(options["target"])
        with client_options(config) as defaults, backup.open("rb") as source:
            run_client(
                os.getenv("MYSQL_BINARY", "mysql"),
                defaults,
                ["--binary-mode", "--default-character-set=utf8mb4", options["target"]],
                source=source,
            )
        self.stdout.write(
            self.style.SUCCESS(f"Backup restored to: {options['target']}")
        )
