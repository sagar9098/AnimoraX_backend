from django.core.management.base import BaseCommand

from apps.themes.services import activate_scheduled_assignments


class Command(BaseCommand):
    help = "Activate theme publications whose scheduled time has arrived."

    def handle(self, *args, **options):
        count = activate_scheduled_assignments()
        self.stdout.write(
            self.style.SUCCESS(f"Activated {count} scheduled theme assignment(s).")
        )
