import json
from dataclasses import dataclass
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.common.outbound import urlopen

from .exceptions import LicenseConfigurationError, LicenseVerificationError


@dataclass(frozen=True)
class VerifiedSale:
    item_id: int
    buyer_username: str
    license_type: str
    purchased_at: datetime
    supported_until: datetime | None


def _aware(value):
    parsed = parse_datetime(value or "")
    if not parsed:
        raise LicenseVerificationError("Envato returned an invalid sale date.")
    return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed


class EnvatoSaleVerifier:
    def verify(self, purchase_code):
        if not settings.ENVATO_AUTHOR_TOKEN:
            raise LicenseConfigurationError("ENVATO_AUTHOR_TOKEN is not configured.")
        url = f"{settings.ENVATO_API_URL}?{urlencode({'code': purchase_code})}"
        request = Request(
            url,
            headers={
                "Authorization": f"Bearer {settings.ENVATO_AUTHOR_TOKEN}",
                "User-Agent": "AnimoraX-License-Server/1.0",
            },
        )
        try:
            with urlopen(request, timeout=10) as response:
                data = json.load(response)
        except HTTPError as error:
            if error.code == 429:
                raise LicenseVerificationError(
                    "Purchase verification is rate limited; retry later."
                ) from error
            if error.code in {401, 403, 404}:
                raise LicenseVerificationError(
                    "The purchase code could not be verified."
                ) from error
            raise LicenseVerificationError(
                "The Envato verification service is unavailable."
            ) from error
        except (URLError, TimeoutError, json.JSONDecodeError) as error:
            raise LicenseVerificationError(
                "The Envato verification service is unavailable."
            ) from error
        item = data.get("item") or {}
        return VerifiedSale(
            item_id=int(item.get("id") or 0),
            buyer_username=data.get("buyer") or "",
            license_type=data.get("license") or "",
            purchased_at=_aware(data.get("sold_at")),
            supported_until=(
                _aware(data["supported_until"]) if data.get("supported_until") else None
            ),
        )


def get_sale_verifier():
    if settings.LICENSE_VERIFIER_MODE != "envato":
        raise LicenseConfigurationError(
            "Only the Envato verifier is permitted outside injected tests."
        )
    return EnvatoSaleVerifier()
