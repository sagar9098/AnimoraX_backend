import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.licensing.crypto import verify_license_token
from apps.licensing.exceptions import LicenseTokenError


class Command(BaseCommand):
    help = "Verify an author-signed license token locally with the public key."

    def add_arguments(self, parser):
        parser.add_argument(
            "--token-file",
            required=True,
            help="Path to a private text file containing only the token.",
        )
        parser.add_argument("--domain", required=True)
        parser.add_argument("--installation-id", required=True)

    def handle(self, *args, **options):
        token_path = Path(options["token_file"]).expanduser().resolve()
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise CommandError(f"Could not read token file: {error}") from error
        if not token:
            raise CommandError("The token file is empty.")
        try:
            claims = verify_license_token(
                token,
                domain=options["domain"].strip().casefold().rstrip("."),
                installation_id=options["installation_id"],
            )
        except LicenseTokenError as error:
            raise CommandError(str(error)) from error
        safe_claims = {
            key: claims[key]
            for key in (
                "product",
                "domain",
                "installation_id",
                "environment",
                "app_version",
                "online_valid_until",
                "grace_until",
                "validation_mode",
            )
        }
        self.stdout.write(json.dumps(safe_claims, indent=2, sort_keys=True))
