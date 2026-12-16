import re
from urllib.parse import urlsplit
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from apps.common.models import MediaAsset


def retain_homepage_media(section, actor):
    ids = set()

    def visit(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"image_url", "dark_image_url"} and isinstance(child, str):
                    match = re.fullmatch(
                        r"/api/(?:backend|v1)/uploads/([0-9a-fA-F-]{36})/download/?",
                        urlsplit(child).path,
                    )
                    if match:
                        ids.add(match.group(1).lower())
                elif isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(section.configuration)
    assets = list(MediaAsset.objects.select_for_update().filter(pk__in=ids))
    if len(assets) != len(ids):
        raise ValidationError("One or more homepage images do not exist.")
    for asset in assets:
        if asset.purpose != "storefront_image" or asset.status != "clean":
            raise ValidationError("Homepage uploads must be clean storefront images.")
        if asset.claimed_at is None:
            if asset.owner_id != actor.pk:
                raise ValidationError(
                    "Upload this image with your administrator account first."
                )
            asset.claimed_at = timezone.now()
            asset.claim_type = "homepage_section"
            asset.claim_id = section.pk
            asset.save(update_fields=("claimed_at", "claim_type", "claim_id"))
