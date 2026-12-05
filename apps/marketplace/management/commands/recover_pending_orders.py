from django.core.management.base import BaseCommand

from apps.marketplace.order_recovery import recover_orders


class Command(BaseCommand):
    help = (
        "Recover expired extra-payment holds and abandoned unpaid "
        "orders; schedule every minute."
    )

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        self.stdout.write(
            str(recover_orders(limit=max(1, min(options["limit"], 1000))))
        )
