from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError

SIGNATURES = {
    "image/jpeg": ((b"\xff\xd8\xff",), {".jpg", ".jpeg"}),
    "image/png": ((b"\x89PNG\r\n\x1a\n",), {".png"}),
    "image/webp": ((b"RIFF",), {".webp"}),
    "application/pdf": ((b"%PDF-",), {".pdf"}),
    "application/zip": ((b"PK\x03\x04", b"PK\x05\x06"), {".zip"}),
}


def validate_uploaded_file(upload):
    if upload.size <= 0:
        raise ValidationError("The uploaded file is empty.")
    if upload.size > settings.MAX_UPLOAD_SIZE:
        raise ValidationError("The uploaded file exceeds the configured size limit.")
    content_type = str(getattr(upload, "content_type", "")).casefold()
    if content_type not in settings.ALLOWED_UPLOAD_CONTENT_TYPES:
        raise ValidationError("The uploaded content type is not allowed.")
    signature_config = SIGNATURES.get(content_type)
    if not signature_config:
        raise ValidationError("The uploaded content type has no signature policy.")
    signatures, extensions = signature_config
    extension = Path(upload.name).suffix.casefold()
    if extension not in extensions:
        raise ValidationError("The file extension does not match its content type.")
    position = upload.tell()
    upload.seek(0)
    header = upload.read(16)
    upload.seek(position)
    if not any(header.startswith(signature) for signature in signatures):
        raise ValidationError("The file signature does not match its content type.")
    if content_type == "image/webp" and header[8:12] != b"WEBP":
        raise ValidationError("The file signature does not match WebP.")
    return upload
