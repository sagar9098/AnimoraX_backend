from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.common.demo_artwork import refresh_demo_artwork


class Command(BaseCommand):
    help = "Repair seeded product images without changing custom merchant uploads."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo artwork repair is restricted to development.")
        self.stdout.write(
            f"Updated artwork for {refresh_demo_artwork()} seeded products."
        )
