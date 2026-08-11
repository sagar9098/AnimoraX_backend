from django.core.management.base import BaseCommand

from apps.themes.services import seed_builtin_themes


class Command(BaseCommand):
    help = "Create or refresh the ten built-in semantic themes."

    def handle(self, *args, **options):
        created, updated = seed_builtin_themes()
        self.stdout.write(
            self.style.SUCCESS(
                f"Built-in themes ready: created={created}, updated={updated}."
            )
        )
