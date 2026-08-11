import uuid
from datetime import timedelta

from django.utils import timezone

from apps.common.models import MediaAsset


def build_clean_media_asset(
    *,
    owner,
    purpose,
    original_name="test.png",
    content_type="image/png",
):
    now = timezone.now()
    return MediaAsset.objects.create(
        owner=owner,
        purpose=purpose,
        original_name=original_name,
        content_type=content_type,
        expected_size=16,
        size=16,
        storage_key=f"tests/{uuid.uuid4().hex}",
        status=MediaAsset.Status.CLEAN,
        sha256="a" * 64,
        expires_at=now + timedelta(minutes=15),
        uploaded_at=now,
        scanned_at=now,
    )
