from django.core.management.base import BaseCommand

from apps.marketplace.erp import dispatch_erp_webhooks


class Command(BaseCommand):
    help = "Deliver queued signed ERP events with bounded retries."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        self.stdout.write(
            str(dispatch_erp_webhooks(max(1, min(1000, options["limit"]))))
        )
