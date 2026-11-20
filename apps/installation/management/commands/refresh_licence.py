from django.core.management.base import BaseCommand

from apps.installation import services


class Command(BaseCommand):
    help = (
        "Re-validate this installation's CodeCanyon licence and check for "
        "updates. Schedule daily; failures never affect the store."
    )

    def handle(self, *args, **options):
        licence = services.refresh(force=True)
        status = services.licence_status(licence)
        self.stdout.write(f"Licence status: {status['status']}")
        if status["last_error"]:
            self.stdout.write(f"Last error: {status['last_error']}")
        if status["update_available"]:
            self.stdout.write(f"Update available: {status['latest_version']}")
