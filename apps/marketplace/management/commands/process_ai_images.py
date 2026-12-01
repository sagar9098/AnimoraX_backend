from django.core.management.base import BaseCommand

from apps.marketplace.ai_images import process_ai_images


class Command(BaseCommand):
    help = (
        "Process queued AI image requests; external billing occurs "
        "only for claimed jobs."
    )

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=10)

    def handle(self, *args, **options):
        self.stdout.write(str(process_ai_images(max(1, min(100, options["limit"])))))
