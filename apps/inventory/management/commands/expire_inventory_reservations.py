from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.inventory.models import InventoryReservation
from apps.inventory.services.stock import (
    InventoryConflict,
    expire_reservation,
)


class Command(BaseCommand):
    help = "Release stock held by active inventory reservations past expiry."

    def handle(self, *args, **options):
        from apps.marketplace.order_recovery import recover_orders

        recover_orders()

        reservation_ids = list(
            InventoryReservation.objects.filter(
                status=InventoryReservation.Status.ACTIVE,
                expires_at__lte=timezone.now(),
            )
            .filter(order_item__isnull=True)
            .values_list("id", flat=True)
        )
        expired_count = 0
        for reservation_id in reservation_ids:
            try:
                expire_reservation(reservation=InventoryReservation(pk=reservation_id))
            except InventoryConflict:
                continue
            expired_count += 1
        self.stdout.write(
            self.style.SUCCESS(f"Expired {expired_count} inventory reservation(s).")
        )
