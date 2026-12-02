from django.core.management.base import BaseCommand

from apps.marketplace.editorial import publish_due_translations
from apps.marketplace.models import RestockSubscription
from apps.marketplace.notifications import notify_restock, process_broadcasts


class Command(BaseCommand):
    help = "Queue due broadcasts and available-product restock notifications."

    def handle(self, *args, **options):
        from apps.marketplace.order_recovery import recover_orders

        recovery = recover_orders()
        restocks = 0
        for variant in (
            RestockSubscription.objects.filter(notified_at__isnull=True)
            .values_list("variant_id", flat=True)
            .distinct()[:200]
        ):
            restocks += notify_restock(variant)
        translations = publish_due_translations()
        broadcasts = process_broadcasts()
        self.stdout.write(
            f"Queued {restocks} restock alerts "
            f"and {broadcasts} broadcast notifications; "
            f"published {translations} translated drafts; recovery: {recovery}."
        )
