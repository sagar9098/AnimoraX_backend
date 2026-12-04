from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.common.database_backup import (
    client_options,
    native_binary,
    restore_arguments,
    restore_tool,
    run_client,
    validate_restore_target,
    verify_database_backup,
)

from .backup_database import sha256_file


class Command(BaseCommand):
    help = "Restore a verified native dump into a separate existing empty database."

    def add_arguments(self, parser):
        parser.add_argument("--backup", required=True)
        parser.add_argument("--target", required=True)
        parser.add_argument("--confirm", required=True)

    def handle(self, *args, **options):
        if options["confirm"] != "RESTORE":
            raise CommandError("Pass --confirm RESTORE to authorize restoration.")
        backup = Path(options["backup"]).resolve()
        verify_database_backup(backup, sha256_file)
        config = validate_restore_target(options["target"])
        with client_options(config) as defaults, backup.open("rb") as source:
            run_client(
                native_binary(restore_tool(config)),
                defaults,
                restore_arguments(config, options["target"]),
                source=source,
            )
        self.stdout.write(
            self.style.SUCCESS(f"Backup restored to: {options['target']}")
        )
