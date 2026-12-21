from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.engagement.models import ProductAnalyticsEvent


class Command(BaseCommand):
    help = "Delete product analytics visitor records older than 90 days."

    def handle(self, *args, **options):
        cutoff = timezone.localdate() - timedelta(days=90)
        deleted, _ = ProductAnalyticsEvent.objects.filter(
            event_date__lt=cutoff
        ).delete()
        self.stdout.write(self.style.SUCCESS(f"Pruned {deleted} analytics rows."))
