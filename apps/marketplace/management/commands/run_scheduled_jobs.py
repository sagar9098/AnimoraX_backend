import logging

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections


class Command(BaseCommand):
    help = (
        "Run one scheduled batch of publication, newsletter, ERP, AI and invoice jobs."
    )

    def handle(self, *args, **options):
        failed = []
        jobs = (
            ("sync_currency_rates", {}),
            ("cleanup_media_assets", {}),
            ("process_marketplace_events", {}),
            ("process_notifications", {"retry_transient": True}),
            ("dispatch_erp_webhooks", {"limit": 100}),
            ("process_ai_images", {"limit": 10}),
            ("send_pending_invoices", {"limit": 100}),
            ("prune_product_analytics", {}),
        )
        for name, kwargs in jobs:
            close_old_connections()
            try:
                call_command(name, stdout=self.stdout, stderr=self.stderr, **kwargs)
            except Exception:
                failed.append(name)
                logging.getLogger("workers.scheduled").exception(
                    "Scheduled job failed: %s", name
                )
            finally:
                close_old_connections()
        if failed:
            raise CommandError("Failed scheduled jobs: " + ", ".join(failed))
