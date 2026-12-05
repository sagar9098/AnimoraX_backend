"""A supervised single-purpose worker; no broker or new runtime dependency."""

import signal
import tempfile
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.marketplace.order_recovery import recover_orders


class Command(BaseCommand):
    help = (
        "Continuously recover abandoned order stock using the admin-configured policy."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--interval",
            type=int,
            default=5,
            help=(
                "Settings polling seconds; admin controls the actual recovery interval."
            ),
        )
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        stopped = False

        def stop(*args):
            nonlocal stopped
            stopped = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        interval = max(5, min(options["interval"], 30))
        limit = max(1, min(options["limit"], 1000))
        heartbeat = Path(tempfile.gettempdir()) / "animorax-order-recovery.heartbeat"
        while not stopped:
            started = time.monotonic()
            close_old_connections()
            try:
                result = recover_orders(limit=limit)
                heartbeat.write_text(str(time.time()), encoding="ascii")
                self.stdout.write(str(result))
            except Exception as error:
                self.stderr.write(
                    f"Order recovery temporarily unavailable ({type(error).__name__})."
                )
            finally:
                close_old_connections()
            while not stopped and time.monotonic() - started < interval:
                time.sleep(1)
