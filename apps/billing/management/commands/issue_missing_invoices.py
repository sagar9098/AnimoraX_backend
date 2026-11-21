from django.core.management.base import BaseCommand

from apps.billing.models import Invoice
from apps.billing.services import MAX_EMAIL_ATTEMPTS, NON_INVOICEABLE, issue_invoice
from apps.orders.models import OrderStatus, SellerOrder


class Command(BaseCommand):
    help = (
        "Issue invoices for confirmed orders placed before billing was enabled. "
        "Safe to re-run; existing invoices are never changed. Customers are not "
        "emailed about these old orders unless --email is given."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--email",
            action="store_true",
            help="Also queue the invoices for emailing to customers.",
        )

    def handle(self, *args, **options):
        issued = []
        pending = (
            SellerOrder.objects.filter(invoice__isnull=True)
            .exclude(status__in=NON_INVOICEABLE)
            .exclude(status=OrderStatus.CANCELLED)
            .order_by("created_at")
        )
        for seller_order in pending.iterator():
            invoice, created = issue_invoice(seller_order)
            if invoice and created:
                issued.append(invoice.pk)
        if issued and not options["email"]:
            # Retry worker skips invoices that used up their attempts.
            Invoice.objects.filter(pk__in=issued).update(
                email_attempts=MAX_EMAIL_ATTEMPTS,
                email_error="Backfilled; not emailed.",
            )
        self.stdout.write(f"Issued {len(issued)} invoice(s).")
