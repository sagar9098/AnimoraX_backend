from django.core.management.base import BaseCommand

from apps.installation.bootstrap import database_closed


class Command(BaseCommand):
    help = "Report installer availability. No private setup key is required."

    def add_arguments(self, parser):
        # Compatibility for older deployment commands; cannot reopen a store.
        parser.add_argument("--rotate", action="store_true")
        parser.add_argument("--if-new", action="store_true")

    def handle(self, *args, **options):
        if database_closed():
            self.stdout.write("Existing installation detected. The /install wizard remains closed.")
        else:
            self.stdout.write("Open your frontend /install page to create the initial administrator. No setup key is required.")
