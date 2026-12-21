from django.core.management.base import BaseCommand

from apps.engagement.delivery import process_pending_notifications


class Command(BaseCommand):
    help = "Deliver queued email, SMS, push, and in-app notifications."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--retry-failed", action="store_true")
        parser.add_argument("--retry-transient", action="store_true")

    def handle(self, *args, **options):
        limit = max(1, min(options["limit"], 1000))
        processed = process_pending_notifications(
            limit=limit,
            retry_failed=options["retry_failed"],
            retry_transient=options["retry_transient"],
        )
        from apps.marketplace.campaign_delivery import reconcile_campaigns

        reconcile_campaigns()
        sent = sum(item.status == item.Status.SENT for item in processed)
        failed = sum(item.status == item.Status.FAILED for item in processed)
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {len(processed)} notifications: "
                f"{sent} sent, {failed} failed."
            )
        )
