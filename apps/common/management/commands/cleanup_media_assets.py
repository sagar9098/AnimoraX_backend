from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.common.media import MediaOperationError, delete_stored_asset
from apps.common.models import MediaAsset


class Command(BaseCommand):
    help = "Expire stale media intents and delete old unclaimed private objects."

    def handle(self, *args, **options):
        from apps.common.database_archives import cleanup_expired_archives
        from apps.common.storage_tasks import process_storage_tasks

        cleanup_expired_archives()
        processed = process_storage_tasks()
        now = timezone.now()
        expired = MediaAsset.objects.filter(
            status__in=(MediaAsset.Status.ISSUED, MediaAsset.Status.UPLOADING),
            expires_at__lte=now,
        ).update(
            status=MediaAsset.Status.FAILED,
            safe_error_code="upload_expired",
            scanned_at=now,
        )
        cutoff = now - timedelta(seconds=settings.MEDIA_UNCLAIMED_RETENTION_SECONDS)
        candidates = list(
            MediaAsset.objects.filter(
                claimed_at__isnull=True,
                created_at__lte=cutoff,
                status__in=(
                    MediaAsset.Status.CLEAN,
                    MediaAsset.Status.QUARANTINED,
                    MediaAsset.Status.FAILED,
                ),
            ).order_by("created_at")
        )
        deleted = 0
        failures = []
        for asset in candidates:
            try:
                with transaction.atomic():
                    locked_asset = MediaAsset.objects.select_for_update().get(
                        pk=asset.pk,
                        claimed_at__isnull=True,
                    )
                    delete_stored_asset(locked_asset)
                    locked_asset.delete()
                deleted += 1
            except (MediaAsset.DoesNotExist, MediaOperationError) as error:
                failures.append(f"{asset.id}: {error}")
        self.stdout.write(
            self.style.SUCCESS(
                f"Expired {expired} intent(s); deleted {deleted} object(s); "
                f"completed {processed} storage task(s)."
            )
        )
        if failures:
            raise CommandError("Media cleanup failures: " + "; ".join(failures))
