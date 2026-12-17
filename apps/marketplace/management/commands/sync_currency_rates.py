from django.core.management.base import BaseCommand

from apps.marketplace.currency_conversion import sync_rates


class Command(BaseCommand):
    help = "Sync enabled automatic currency rates when the two-hour window is due."

    def handle(self, *args, **options):
        self.stdout.write(str(sync_rates()))
