import hashlib
import json
import os
import socket
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.signing import BadSignature, SignatureExpired, dumps, loads
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.common.outbound import urlopen

from .media_errors import MediaOperationError
from .models import MediaAsset
from .uploads import SIGNATURES, validate_uploaded_file

UPLOAD_TOKEN_SALT = "animorax.media-upload.v1"
IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
DOCUMENT_TYPES = IMAGE_TYPES | {"application/pdf"}
PURPOSE_CONTENT_TYPES = {
    MediaAsset.Purpose.PRODUCT_IMAGE: IMAGE_TYPES,
    MediaAsset.Purpose.STOREFRONT_IMAGE: IMAGE_TYPES,
    MediaAsset.Purpose.REVIEW_MEDIA: IMAGE_TYPES,
    MediaAsset.Purpose.RETURN_EVIDENCE: DOCUMENT_TYPES,
    MediaAsset.Purpose.SUPPORT_ATTACHMENT: DOCUMENT_TYPES,
    MediaAsset.Purpose.SELLER_KYC: DOCUMENT_TYPES,
    MediaAsset.Purpose.DIGITAL_PRODUCT: frozenset(
        {"application/pdf", "application/zip"}
    ),
}


@dataclass(frozen=True)
class ScanResult:
    clean: bool
    reference: str
    safe_error_code: str = ""


def post_provider_json(url, payload, token_env_var, timeout):
    parsed = urlparse(url)
    local_development = settings.DEBUG and parsed.hostname in {
        "localhost",
        "127.0.0.1",
    }
    if parsed.scheme != "https" and not local_development:
        raise MediaOperationError(
            "invalid_provider_endpoint",
            "The media provider endpoint is invalid.",
            unavailable=True,
        )
    token = os.getenv(token_env_var, "") if token_env_var else ""
    if token_env_var and not token:
        raise MediaOperationError(
            "missing_provider_credentials",
            "Media provider credentials are unavailable.",
            unavailable=True,
        )
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310
            body = response.read().decode("utf-8")
    except HTTPError as error:
        raise MediaOperationError(
            f"provider_http_{error.code}",
            "The media provider rejected the request.",
            unavailable=True,
        ) from error
    except (TimeoutError, URLError, OSError) as error:
        raise MediaOperationError(
            "provider_unavailable",
            "The media provider is unavailable.",
            unavailable=True,
        ) from error
    try:
        result = json.loads(body) if body else {}
    except json.JSONDecodeError as error:
        raise MediaOperationError(
            "invalid_provider_response",
            "The media provider returned an invalid response.",
            unavailable=True,
        ) from error
    if not isinstance(result, dict):
        raise MediaOperationError(
            "invalid_provider_response",
            "The media provider returned an invalid response.",
            unavailable=True,
        )
    return result


def _extension_for(filename, content_type):
    extension = Path(filename).suffix.casefold()
    signature = SIGNATURES.get(content_type)
    if not signature or extension not in signature[1]:
        raise ValidationError(
            {"original_name": "The file extension does not match its content type."}
        )
    return extension


def create_media_asset(*, owner, purpose, original_name, content_type, size):
    from .media_storage import default_storage

    if purpose == MediaAsset.Purpose.STOREFRONT_IMAGE and not (
        owner.is_superuser or owner.groups.filter(name="admin").exists()
    ):
        raise PermissionDenied("Only administrators can upload storefront artwork.")

    content_type = content_type.casefold()
    if purpose not in PURPOSE_CONTENT_TYPES:
        raise ValidationError({"purpose": "This media purpose is not supported."})
    if content_type not in PURPOSE_CONTENT_TYPES[purpose]:
        raise ValidationError(
            {"content_type": "This content type is not allowed for the media purpose."}
        )
    if size <= 0 or size > settings.MAX_UPLOAD_SIZE:
        raise ValidationError(
            {"size": "The file size must be within the configured upload limit."}
        )
    clean_name = Path(original_name).name
    if not clean_name or len(clean_name) > 255:
        raise ValidationError({"original_name": "A valid file name is required."})
    extension = _extension_for(clean_name, content_type)
    asset_id = uuid.uuid4()
    storage_key = (
        f"{owner.id}/{purpose}/{timezone.now():%Y/%m}/{asset_id.hex}{extension}"
    )
    backend, account_id = default_storage()
    return MediaAsset.objects.create(
        id=asset_id,
        owner=owner,
        purpose=purpose,
        original_name=clean_name,
        content_type=content_type,
        expected_size=size,
        storage_key=storage_key,
        storage_backend=backend,
        storage_account_id=account_id,
        expires_at=timezone.now()
        + timedelta(seconds=settings.MEDIA_UPLOAD_TTL_SECONDS),
    )


def upload_token(asset):
    return dumps({"asset": str(asset.id)}, salt=UPLOAD_TOKEN_SALT, compress=True)


def verify_upload_token(asset, token):
    try:
        payload = loads(
            token,
            salt=UPLOAD_TOKEN_SALT,
            max_age=settings.MEDIA_UPLOAD_TTL_SECONDS,
        )
    except (BadSignature, SignatureExpired) as error:
        raise PermissionDenied("The upload signature is invalid or expired.") from error
    if payload != {"asset": str(asset.id)}:
        raise PermissionDenied("The upload signature does not match this asset.")


def issue_upload_target(asset):
    if asset.storage_backend in {"local", "s3", "cloudinary"}:
        token = upload_token(asset)
        return {
            "upload_url": f"/api/backend/uploads/{asset.id}/content/?token={token}",
            "upload_headers": {},
            "upload_method": "POST",
        }
    if asset.storage_backend == "custom_http":
        result = post_provider_json(
            settings.MEDIA_STORAGE_SIGN_ENDPOINT,
            {
                "asset_id": str(asset.id),
                "storage_key": asset.storage_key,
                "content_type": asset.content_type,
                "size": asset.expected_size,
                "expires_in": settings.MEDIA_UPLOAD_TTL_SECONDS,
            },
            settings.MEDIA_STORAGE_TOKEN_ENV_VAR,
            settings.MEDIA_PROVIDER_TIMEOUT_SECONDS,
        )
        upload_url = result.get("upload_url")
        upload_headers = result.get("upload_headers", {})
        upload_method = result.get("upload_method", "PUT")
        if (
            not isinstance(upload_url, str)
            or urlparse(upload_url).scheme != "https"
            or not isinstance(upload_headers, dict)
            or upload_method not in {"POST", "PUT"}
        ):
            raise MediaOperationError(
                "invalid_provider_response",
                "The storage provider did not return a secure upload target.",
                unavailable=True,
            )
        return {
            "upload_url": upload_url,
            "upload_headers": upload_headers,
            "upload_method": upload_method,
        }
    raise MediaOperationError(
        "storage_not_configured",
        "Media storage is not configured.",
        unavailable=True,
    )


def _signature_scan(upload):
    position = upload.tell()
    upload.seek(0)
    digest = hashlib.sha256()
    infected = False
    for chunk in iter(lambda: upload.read(64 * 1024), b""):
        digest.update(chunk)
        if b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in chunk:
            infected = True
    upload.seek(position)
    return ScanResult(
        clean=not infected,
        reference=f"signature-{digest.hexdigest()[:24]}",
        safe_error_code="malware_detected" if infected else "",
    )


def _clamav_scan(upload):
    position = upload.tell()
    upload.seek(0)
    try:
        with socket.create_connection(
            (settings.CLAMAV_HOST, settings.CLAMAV_PORT),
            timeout=settings.MEDIA_PROVIDER_TIMEOUT_SECONDS,
        ) as connection:
            connection.sendall(b"zINSTREAM\0")
            for chunk in iter(lambda: upload.read(64 * 1024), b""):
                connection.sendall(len(chunk).to_bytes(4, "big"))
                connection.sendall(chunk)
            connection.sendall((0).to_bytes(4, "big"))
            response = connection.recv(4096).decode("utf-8", errors="replace")
    except (TimeoutError, OSError) as error:
        raise MediaOperationError(
            "scanner_unavailable",
            "The malware scanner is unavailable.",
            unavailable=True,
        ) from error
    finally:
        upload.seek(position)
    response = response.rstrip("\0\n")
    if response.endswith("OK"):
        return ScanResult(clean=True, reference=response[:128])
    if "FOUND" in response:
        return ScanResult(
            clean=False,
            reference=response[:128],
            safe_error_code="malware_detected",
        )
    raise MediaOperationError(
        "invalid_scanner_response",
        "The malware scanner returned an invalid response.",
        unavailable=True,
    )


def scan_local_upload(upload):
    if settings.MEDIA_SCANNER_BACKEND == "none":
        # File type/size/signature/ownership validation is applied by the upload
        # flow before this function. Do not claim an antivirus scan occurred.
        return ScanResult(clean=True, reference="not-scanned:disabled")
    if settings.MEDIA_SCANNER_BACKEND == "signature":
        return _signature_scan(upload)
    if settings.MEDIA_SCANNER_BACKEND == "clamav":
        return _clamav_scan(upload)
    raise MediaOperationError(
        "scanner_not_configured",
        "The malware scanner is not configured.",
        unavailable=True,
    )


def mark_asset_failure(asset, safe_code, *, quarantined=True):
    asset.status = (
        MediaAsset.Status.QUARANTINED if quarantined else MediaAsset.Status.FAILED
    )
    asset.safe_error_code = safe_code
    asset.scanned_at = timezone.now()
    asset.save(update_fields=("status", "safe_error_code", "scanned_at"))


def accept_local_upload(*, asset_id, token, upload):
    asset = MediaAsset.objects.get(pk=asset_id)
    verify_upload_token(asset, token)
    if asset.status != MediaAsset.Status.ISSUED:
        raise ValidationError("This upload intent has already been used.")
    if asset.expires_at <= timezone.now():
        mark_asset_failure(asset, "upload_expired", quarantined=False)
        raise ValidationError("This upload intent has expired.")
    claimed = MediaAsset.objects.filter(
        pk=asset_id,
        status=MediaAsset.Status.ISSUED,
    ).update(status=MediaAsset.Status.UPLOADING)
    if not claimed:
        raise ValidationError("This upload intent has already been used.")
    asset.status = MediaAsset.Status.UPLOADING
    if upload.size != asset.expected_size:
        mark_asset_failure(asset, "size_mismatch")
        raise ValidationError("The uploaded size does not match the intent.")
    if upload.content_type.casefold() != asset.content_type:
        mark_asset_failure(asset, "content_type_mismatch")
        raise ValidationError("The uploaded content type does not match the intent.")
    upload.name = asset.original_name
    try:
        validate_uploaded_file(upload)
    except ValidationError:
        mark_asset_failure(asset, "invalid_file")
        raise
    try:
        scan = scan_local_upload(upload)
    except MediaOperationError as error:
        mark_asset_failure(asset, error.safe_code, quarantined=False)
        raise
    if not scan.clean:
        asset.scan_reference = scan.reference
        mark_asset_failure(asset, scan.safe_error_code)
        asset.save(update_fields=("scan_reference",))
        raise ValidationError("The uploaded file did not pass malware scanning.")
    upload.seek(0)
    digest = hashlib.sha256()
    for chunk in iter(lambda: upload.read(64 * 1024), b""):
        digest.update(chunk)
    upload.seek(0)
    from .media_storage import read_blob, save_blob

    asset.sha256 = digest.hexdigest()
    try:
        asset.storage_metadata = save_blob(asset, upload)
        if asset.storage_backend == "cloudinary":
            # Account delivery restrictions must fail before a file becomes usable.
            read_blob(asset)
    except MediaOperationError as error:
        mark_asset_failure(asset, error.safe_code, quarantined=False)
        raise
    now = timezone.now()
    asset.status = MediaAsset.Status.CLEAN
    asset.size = upload.size
    asset.sha256 = digest.hexdigest()
    asset.scan_reference = scan.reference
    asset.safe_error_code = ""
    asset.uploaded_at = now
    asset.scanned_at = None if settings.MEDIA_SCANNER_BACKEND == "none" else now
    asset.save(
        update_fields=(
            "status",
            "size",
            "sha256",
            "scan_reference",
            "safe_error_code",
            "uploaded_at",
            "scanned_at",
            "storage_metadata",
        )
    )
    return asset


def complete_remote_upload(asset):
    if asset.status not in (MediaAsset.Status.ISSUED, MediaAsset.Status.FAILED):
        raise ValidationError("This upload intent has already been completed.")
    if asset.expires_at <= timezone.now():
        mark_asset_failure(asset, "upload_expired", quarantined=False)
        raise ValidationError("This upload intent has expired.")
    claimed = MediaAsset.objects.filter(
        pk=asset.pk,
        status__in=(MediaAsset.Status.ISSUED, MediaAsset.Status.FAILED),
    ).update(status=MediaAsset.Status.UPLOADING)
    if not claimed:
        raise ValidationError("This upload intent has already been completed.")
    try:
        result = post_provider_json(
            settings.MEDIA_SCANNER_ENDPOINT,
            {
                "asset_id": str(asset.id),
                "storage_key": asset.storage_key,
                "content_type": asset.content_type,
                "expected_size": asset.expected_size,
            },
            settings.MEDIA_SCANNER_TOKEN_ENV_VAR,
            settings.MEDIA_PROVIDER_TIMEOUT_SECONDS,
        )
    except MediaOperationError as error:
        MediaAsset.objects.filter(
            pk=asset.pk,
            status=MediaAsset.Status.UPLOADING,
        ).update(
            status=MediaAsset.Status.FAILED,
            safe_error_code=error.safe_code,
            scanned_at=timezone.now(),
        )
        raise
    clean = result.get("clean")
    size = result.get("size")
    digest = result.get("sha256")
    if (
        not isinstance(clean, bool)
        or not isinstance(size, int)
        or not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdefABCDEF" for character in digest)
    ):
        MediaAsset.objects.filter(
            pk=asset.pk,
            status=MediaAsset.Status.UPLOADING,
        ).update(
            status=MediaAsset.Status.FAILED,
            safe_error_code="invalid_scanner_response",
            scanned_at=timezone.now(),
        )
        raise MediaOperationError(
            "invalid_scanner_response",
            "The malware scanner returned an invalid response.",
            unavailable=True,
        )
    with transaction.atomic():
        asset = MediaAsset.objects.select_for_update().get(
            pk=asset.pk,
            status=MediaAsset.Status.UPLOADING,
        )
        now = timezone.now()
        asset.size = size
        asset.sha256 = digest
        asset.scan_reference = str(result.get("reference", ""))[:128]
        asset.uploaded_at = now
        asset.scanned_at = now
        if size != asset.expected_size:
            asset.status = MediaAsset.Status.QUARANTINED
            asset.safe_error_code = "size_mismatch"
        elif clean:
            asset.status = MediaAsset.Status.CLEAN
            asset.safe_error_code = ""
        else:
            asset.status = MediaAsset.Status.QUARANTINED
            asset.safe_error_code = "malware_detected"
        asset.save()
    if asset.status != MediaAsset.Status.CLEAN:
        raise ValidationError("The uploaded file did not pass malware scanning.")
    return asset


def claim_media_assets(*, owner, asset_ids, purpose, claim_type, claim_id):
    if len(asset_ids) != len(set(asset_ids)):
        raise ValidationError("Media assets cannot be repeated.")
    assets = list(
        MediaAsset.objects.select_for_update().filter(id__in=asset_ids).order_by("id")
    )
    if len(assets) != len(asset_ids):
        raise ValidationError("One or more media assets do not exist.")
    now = timezone.now()
    for asset in assets:
        if asset.owner_id != owner.id:
            raise ValidationError("One or more media assets belong to another user.")
        if asset.purpose != purpose:
            raise ValidationError("A media asset has the wrong purpose.")
        if asset.status != MediaAsset.Status.CLEAN:
            raise ValidationError("Every media asset must pass scanning first.")
        if asset.claimed_at is not None:
            raise ValidationError("A media asset has already been claimed.")
        asset.claimed_at = now
        asset.claim_type = claim_type
        asset.claim_id = claim_id
        asset.save(update_fields=("claimed_at", "claim_type", "claim_id"))
    return assets


def local_asset_path(asset):
    root = Path(settings.PRIVATE_MEDIA_ROOT).resolve()
    path = (root / asset.storage_key).resolve()
    if root not in path.parents:
        raise MediaOperationError("invalid_storage_key", "The media key is invalid.")
    return path


def remote_download_url(asset):
    if asset.storage_backend in {"s3", "cloudinary"}:
        from .media_storage import download_url

        return download_url(asset)
    result = post_provider_json(
        settings.MEDIA_STORAGE_DOWNLOAD_ENDPOINT,
        {
            "asset_id": str(asset.id),
            "storage_key": asset.storage_key,
            "expires_in": settings.MEDIA_DOWNLOAD_TTL_SECONDS,
        },
        settings.MEDIA_STORAGE_TOKEN_ENV_VAR,
        settings.MEDIA_PROVIDER_TIMEOUT_SECONDS,
    )
    url = result.get("download_url")
    if not isinstance(url, str) or urlparse(url).scheme != "https":
        raise MediaOperationError(
            "invalid_provider_response",
            "The storage provider did not return a secure download target.",
            unavailable=True,
        )
    return url


def delete_stored_asset(asset):
    if asset.storage_backend == "local":
        FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT).delete(
            asset.storage_key
        )
        return
    if asset.storage_backend == "custom_http":
        result = post_provider_json(
            settings.MEDIA_STORAGE_DELETE_ENDPOINT,
            {"asset_id": str(asset.id), "storage_key": asset.storage_key},
            settings.MEDIA_STORAGE_TOKEN_ENV_VAR,
            settings.MEDIA_PROVIDER_TIMEOUT_SECONDS,
        )
        if result.get("deleted") is not True:
            raise MediaOperationError(
                "invalid_provider_response",
                "The storage provider did not confirm object deletion.",
                unavailable=True,
            )
        return
    if asset.storage_backend in {"s3", "cloudinary"}:
        from .media_storage import delete_blob

        delete_blob(asset)
        return
    raise MediaOperationError(
        "storage_not_configured",
        "Media storage is not configured.",
        unavailable=True,
    )


def can_access_media(user, asset):
    from apps.engagement.models import ReviewMedia, SupportMessage
    from apps.products.models import ProductImage
    from apps.returns.models import ReturnEvidence

    if user.is_authenticated and (asset.owner_id == user.id or user.is_staff):
        return True
    if asset.purpose == MediaAsset.Purpose.STOREFRONT_IMAGE:
        from apps.storefront.effects import effect_artwork_query
        from apps.storefront.models import StorefrontBranding

        if StorefrontBranding.objects.filter(
            effect_artwork_query(asset.id), pk=1
        ).exists():
            return True
        from apps.storefront.models import HomepageSection
        from django.db.models import Q
        from django.utils import timezone
        from urllib.parse import urlsplit
        import re

        def references(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in {"image_url", "dark_image_url"} and isinstance(
                        child, str
                    ):
                        match = re.fullmatch(
                            r"/api/(?:backend|v1)/uploads/([0-9a-fA-F-]{36})/download/?",
                            urlsplit(child).path,
                        )
                        if match and match.group(1).lower() == str(asset.id):
                            return True
                    elif isinstance(child, (dict, list)) and references(child):
                        return True
            elif isinstance(value, list):
                return any(references(child) for child in value)
            return False

        now = timezone.now()
        audience = ("all", "customer") if user.is_authenticated else ("all", "guest")
        sections = HomepageSection.objects.filter(
            Q(starts_at__isnull=True) | Q(starts_at__lte=now),
            Q(ends_at__isnull=True) | Q(ends_at__gte=now),
            is_active=True,
            audience__in=audience,
        ).values_list("configuration", flat=True)
        return any(references(config) for config in sections)
    if ProductImage.objects.filter(
        asset_id=asset.id,
        product__status="approved",
    ).exists():
        return True
    if ReviewMedia.objects.filter(
        asset_id=asset.id,
        product_review__status="approved",
    ).exists():
        return True
    if not user.is_authenticated:
        return False
    if ReturnEvidence.objects.filter(
        asset_id=asset.id,
        return_request__seller_order__seller_id=user.id,
    ).exists():
        return True
    support_message = SupportMessage.objects.filter(attachment_asset_id=asset.id)
    if not support_message.exists():
        return False
    return (
        support_message.filter(ticket__customer_id=user.id).exists()
        or support_message.filter(ticket__assigned_to_id=user.id).exists()
        or user.groups.filter(name__in=("admin", "support_agent")).exists()
    )


def public_image_download_asset(request):
    """Resolve only clean, anonymously accessible images on the download route."""
    import re

    from django.contrib.auth.models import AnonymousUser

    if hasattr(request, "_public_image_download_asset"):
        return request._public_image_download_asset
    asset = None
    match = re.fullmatch(r"/api/v1/uploads/([0-9a-fA-F-]{36})/download/", request.path)
    if request.method in ("GET", "HEAD") and match:
        from uuid import UUID

        try:
            asset_id = UUID(match.group(1))
        except ValueError:
            asset_id = None
        if asset_id:
            candidate = MediaAsset.objects.filter(
                pk=asset_id,
                status=MediaAsset.Status.CLEAN,
                purpose__in=("product_image", "storefront_image", "review_media"),
                content_type__in=IMAGE_TYPES,
            ).first()
            if candidate and can_access_media(AnonymousUser(), candidate):
                asset = candidate
    request._public_image_download_asset = asset
    return asset
