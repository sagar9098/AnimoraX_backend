from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from rest_framework.exceptions import APIException

from apps.installation.bootstrap import database_closed, prepare_key


class Command(BaseCommand):
    help = (
        "Arm the one-time /install wizard for an empty store and "
        "print its private setup key."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--rotate",
            action="store_true",
            help="Replace an unused/expired key; cannot reopen a completed store.",
        )
        parser.add_argument(
            "--if-new",
            action="store_true",
            help=(
                "Leave an existing store closed and exit successfully, for "
                "deployment scripts."
            ),
        )

    def handle(self, *args, **options):
        try:
            if options["if_new"] and database_closed():
                self.stdout.write(
                    "Existing installation detected. The /install wizard "
                    "remains closed."
                )
                return
            key = prepare_key(rotate=options["rotate"])
            if key:
                Path(settings.PRIVATE_MEDIA_ROOT).mkdir(parents=True, exist_ok=True)
        except (DatabaseError, APIException, OSError) as error:
            raise CommandError(
                "Cannot prepare first setup. Use a configured empty MySQL "
                "or PostgreSQL database, apply migrations, and check "
                "private-directory permissions. Existing users/completed "
                "installations cannot be reset."
            ) from error
        if key is None:
            self.stdout.write(
                "An unused setup key already exists. Use --rotate if you "
                "lost it. No existing settings were changed."
            )
            return
        self.stdout.write(
            "Open your frontend /install page. This private setup key "
            "expires in 24 hours:"
        )
        self.stdout.write(key)
        self.stdout.write(
            "Keep the key private. It authorizes first-admin creation "
            "and stops working after setup completes."
        )
