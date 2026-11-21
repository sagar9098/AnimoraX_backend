from django.core.management.base import BaseCommand

from apps.billing.services import send_pending_invoice_emails


class Command(BaseCommand):
    help = (
        "Retry emailing invoices that have not been delivered yet. "
        "Schedule every few minutes."
    )

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        sent = send_pending_invoice_emails(limit=options["limit"])
        self.stdout.write(f"Invoice emails sent for {sent} order(s).")
