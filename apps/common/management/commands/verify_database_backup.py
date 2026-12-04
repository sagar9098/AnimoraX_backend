from pathlib import Path

from django.core.management.base import BaseCommand

from apps.common.database_backup import verify_database_backup

from .backup_database import sha256_file


class Command(BaseCommand):
    help = "Verify a native database backup checksum, manifest and completion markers."

    def add_arguments(self, parser):
        parser.add_argument("--backup", required=True)

    def handle(self, *args, **options):
        backup = Path(options["backup"]).resolve()
        verify_database_backup(backup, sha256_file)
        self.stdout.write(self.style.SUCCESS(f"Backup verified: {backup}"))
