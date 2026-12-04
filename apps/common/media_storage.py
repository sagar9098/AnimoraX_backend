"""Per-file storage routing. Changing the default never changes an old file's origin."""

import base64
import hashlib
import json
import time
from types import SimpleNamespace

import boto3
import cloudinary.uploader
import cloudinary.utils
from botocore.config import Config
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.files.storage import FileSystemStorage

from .media_errors import MediaOperationError
from .models import MediaStorageAccount, MediaStorageSettings


def _cipher():
    secret = getattr(settings, "MEDIA_STORAGE_ENCRYPTION_KEY", "")
    if secret:
        return Fernet(secret.encode())
    key = hashlib.sha256((settings.SECRET_KEY + ":media-storage:v1").encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_credentials(values):
    return _cipher().encrypt(json.dumps(values).encode())


def credentials(account):
    try:
        return json.loads(_cipher().decrypt(bytes(account.encrypted_credentials)))
    except (InvalidToken, ValueError, TypeError) as error:
        raise MediaOperationError(
            "storage_credentials_unavailable",
            "Storage credentials cannot be decrypted.",
            unavailable=True,
        ) from error


def default_storage():
    config, _ = MediaStorageSettings.objects.get_or_create(
        pk=1, defaults={"default_backend": settings.MEDIA_STORAGE_BACKEND}
    )
    if config.default_backend in {"s3", "cloudinary"}:
        if (
            not config.default_account_id
            or config.default_account.provider != config.default_backend
        ):
            raise MediaOperationError(
                "storage_not_configured",
                "Configure storage credentials first.",
                unavailable=True,
            )
    return config.default_backend, config.default_account_id


def _s3(account):
    values = credentials(account)
    return boto3.client(
        "s3",
        region_name=account.options["region"],
        aws_access_key_id=values["access_key_id"],
        aws_secret_access_key=values["secret_access_key"],
        aws_session_token=values.get("session_token") or None,
        config=Config(
            signature_version="s3v4",
            connect_timeout=10,
            read_timeout=30,
            retries={"max_attempts": 2},
        ),
    )


def _cloud(account):
    return {
        **credentials(account),
        "cloud_name": account.options["cloud_name"],
        "secure": True,
        "timeout": 30,
    }


def _account(blob):
    account = MediaStorageAccount.objects.get(pk=blob.storage_account_id)
    if account.provider != blob.storage_backend:
        raise ValueError("Storage account mismatch")
    return account


def snapshot(asset):
    return {
        "id": str(asset.id),
        "storage_backend": asset.storage_backend,
        "storage_account_id": str(asset.storage_account_id)
        if asset.storage_account_id
        else None,
        "storage_key": asset.storage_key,
        "storage_metadata": asset.storage_metadata,
        "content_type": asset.content_type,
        "original_name": asset.original_name,
    }


def blob_from_snapshot(value):
    return SimpleNamespace(**value)


def save_blob(asset, upload):
    """Validate/scan before calling. Never overwrite an existing object."""
    try:
        if asset.storage_backend == "local":
            storage = FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT)
            name = storage.save(asset.storage_key, upload)
            if name != asset.storage_key:
                storage.delete(name)
                raise ValueError("Storage key already exists")
            return {}
        account = _account(asset)
        if asset.storage_backend == "s3":
            client = _s3(account)
            result = client.put_object(
                Bucket=account.options["bucket"],
                Key=asset.storage_key,
                Body=upload,
                ContentType=asset.content_type,
                ContentLength=asset.expected_size,
                Metadata={"sha256": asset.sha256},
                IfNoneMatch="*",
            )
            metadata = {"version_id": result.get("VersionId")}
            head = client.head_object(
                Bucket=account.options["bucket"],
                Key=asset.storage_key,
                **(
                    {"VersionId": metadata["version_id"]}
                    if metadata["version_id"]
                    else {}
                ),
            )
            if (
                head["ContentLength"] != asset.expected_size
                or head.get("Metadata", {}).get("sha256") != asset.sha256
            ):
                raise ValueError("Storage verification failed")
            return metadata
        if asset.storage_backend == "cloudinary":
            # Raw authenticated objects preserve original bytes, including PDFs/ZIPs.
            result = cloudinary.uploader.upload(
                upload,
                public_id=asset.storage_key,
                resource_type="raw",
                type="authenticated",
                overwrite=False,
                unique_filename=False,
                use_filename=False,
                **_cloud(account),
            )
            if (
                result.get("public_id") != asset.storage_key
                or result.get("bytes") != asset.expected_size
            ):
                raise ValueError("Storage verification failed")
            return {
                "resource_type": "raw",
                "public_id": result["public_id"],
                "format": result.get("format"),
            }
        raise ValueError("Unsupported storage")
    except MediaOperationError:
        raise
    except Exception as error:
        # SDK errors can include account identifiers or signed URLs; never return them.
        raise MediaOperationError(
            "storage_write_failed",
            "The file could not be saved to the selected storage.",
            unavailable=True,
        ) from error


def download_url(asset):
    try:
        account = _account(asset)
        if asset.storage_backend == "s3":
            params = {
                "Bucket": account.options["bucket"],
                "Key": asset.storage_key,
                "ResponseContentType": asset.content_type,
            }
            version = asset.storage_metadata.get("version_id")
            if version:
                params["VersionId"] = version
            return _s3(account).generate_presigned_url(
                "get_object",
                Params=params,
                ExpiresIn=settings.MEDIA_DOWNLOAD_TTL_SECONDS,
            )
        if asset.storage_backend == "cloudinary":
            return cloudinary.utils.private_download_url(
                asset.storage_metadata.get("public_id", asset.storage_key),
                None,
                resource_type="raw",
                type="authenticated",
                attachment=False,
                expires_at=int(time.time()) + settings.MEDIA_DOWNLOAD_TTL_SECONDS,
                **_cloud(account),
            )
        raise ValueError("Unsupported storage")
    except MediaOperationError:
        raise
    except Exception as error:
        raise MediaOperationError(
            "storage_read_failed", "The media storage is unavailable.", unavailable=True
        ) from error


def delete_blob(blob):
    from .media import local_asset_path, post_provider_json

    try:
        if blob.storage_backend == "local":
            path = local_asset_path(blob)
            path.unlink(missing_ok=True)
            return
        if blob.storage_backend == "custom_http":
            result = post_provider_json(
                settings.MEDIA_STORAGE_DELETE_ENDPOINT,
                {"asset_id": str(blob.id), "storage_key": blob.storage_key},
                settings.MEDIA_STORAGE_TOKEN_ENV_VAR,
                settings.MEDIA_PROVIDER_TIMEOUT_SECONDS,
            )
            if result.get("deleted") is not True:
                raise ValueError("Deletion not confirmed")
            return
        account = _account(blob)
        if blob.storage_backend == "s3":
            params = {"Bucket": account.options["bucket"], "Key": blob.storage_key}
            version = blob.storage_metadata.get("version_id")
            if version:
                params["VersionId"] = version
            _s3(account).delete_object(**params)
            return
        if blob.storage_backend == "cloudinary":
            result = cloudinary.uploader.destroy(
                blob.storage_metadata.get("public_id", blob.storage_key),
                resource_type="raw",
                type="authenticated",
                invalidate=True,
                **_cloud(account),
            )
            if result.get("result") not in {"ok", "not found"}:
                raise ValueError("Deletion not confirmed")
            return
        raise ValueError("Unsupported storage")
    except MediaOperationError:
        raise
    except Exception as error:
        raise MediaOperationError(
            "storage_delete_failed",
            "Storage deletion will be retried.",
            unavailable=True,
        ) from error


def read_blob(asset):
    from .media import local_asset_path, remote_download_url
    from .outbound import urlopen

    try:
        if asset.storage_backend == "local":
            with local_asset_path(asset).open("rb") as source:
                content = source.read(settings.MAX_UPLOAD_SIZE + 1)
        else:
            with urlopen(remote_download_url(asset), timeout=30) as source:
                source.remaining = settings.MAX_UPLOAD_SIZE
                content = source.read(settings.MAX_UPLOAD_SIZE + 1)
    except MediaOperationError:
        raise
    except Exception as error:
        raise MediaOperationError(
            "storage_read_failed", "The media storage is unavailable.", unavailable=True
        ) from error
    if (
        len(content) > settings.MAX_UPLOAD_SIZE
        or hashlib.sha256(content).hexdigest() != asset.sha256
    ):
        raise MediaOperationError(
            "storage_integrity_failed",
            "The original file failed integrity verification.",
        )
    return content
