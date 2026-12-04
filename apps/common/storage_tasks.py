"""Commit-safe file relocation and retryable deletion of superseded objects."""

import logging
import uuid
from datetime import timedelta
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone

from .media_errors import MediaOperationError
from .media_storage import (
    blob_from_snapshot,
    default_storage,
    delete_blob,
    read_blob,
    save_blob,
    snapshot,
)
from .models import MediaAsset, MediaStorageTask

log = logging.getLogger(__name__)


def enqueue(operation, payload):
    task = MediaStorageTask.objects.create(operation=operation, payload=payload)
    transaction.on_commit(lambda: _run_safely(task.pk))
    return task


def _run_safely(task_id):
    try:
        process_storage_tasks(task_id=task_id, limit=1)
    except Exception:
        log.warning("Media storage task %s remains queued", task_id)


def schedule_asset_relocation(asset_id):
    if not asset_id:
        return
    with transaction.atomic():
        asset = MediaAsset.objects.select_for_update().get(pk=asset_id)
        backend, account_id = default_storage()
        if backend == "custom_http" or (
            asset.storage_backend,
            asset.storage_account_id,
        ) == (backend, account_id):
            return
        asset.storage_revision += 1
        asset.save(update_fields=("storage_revision",))
        enqueue(
            "relocate",
            {
                "asset_id": str(asset.pk),
                "backend": backend,
                "account_id": str(account_id) if account_id else None,
                "revision": asset.storage_revision,
            },
        )


def schedule_retirement(asset_id):
    if asset_id:
        enqueue("retire", {"asset_id": str(asset_id)})


def _referenced(asset):
    for relation in asset._meta.related_objects:
        accessor = relation.get_accessor_name()
        if relation.one_to_one:
            if hasattr(asset, accessor):
                return True
        elif getattr(asset, accessor).exists():
            return True
    return False


def _relocate(payload):
    target = None
    written = False
    try:
        with transaction.atomic():
            asset = (
                MediaAsset.objects.select_for_update()
                .filter(pk=payload["asset_id"])
                .first()
            )
            if (
                not asset
                or asset.status != "clean"
                or asset.storage_revision != payload["revision"]
            ):
                return
            if not _referenced(asset):
                return
            if asset.storage_backend == payload["backend"] and str(
                asset.storage_account_id or ""
            ) == str(payload["account_id"] or ""):
                return
            content = read_blob(asset)
            previous = snapshot(asset)
            asset.storage_backend = payload["backend"]
            asset.storage_account_id = payload["account_id"]
            asset.storage_key = str(
                Path(asset.storage_key).parent
                / (uuid.uuid4().hex + Path(asset.original_name).suffix)
            ).replace("\\", "/")
            asset.storage_metadata = {}
            target = asset
            upload = SimpleUploadedFile(
                asset.original_name, content, content_type=asset.content_type
            )
            asset.storage_metadata = save_blob(asset, upload)
            written = True
            # Verify the destination bytes before switching the database pointer.
            read_blob(asset)
            asset.save(
                update_fields=(
                    "storage_backend",
                    "storage_account",
                    "storage_key",
                    "storage_metadata",
                )
            )
            enqueue("delete", previous)
    except Exception:
        if written and target is not None:
            # Database rollback leaves the old pointer intact; remove the unused copy.
            try:
                delete_blob(target)
            except Exception:
                enqueue("delete", snapshot(target))
        raise


def _retire(payload):
    with transaction.atomic():
        asset = (
            MediaAsset.objects.select_for_update()
            .filter(pk=payload["asset_id"])
            .first()
        )
        if not asset or _referenced(asset):
            return
        old = snapshot(asset)
        asset.status = MediaAsset.Status.FAILED
        asset.safe_error_code = "superseded"
        asset.save(update_fields=("status", "safe_error_code"))
        enqueue("delete", old)


def process_storage_tasks(*, task_id=None, limit=50):
    now = timezone.now()
    MediaStorageTask.objects.filter(
        status="processing", updated_at__lt=now - timedelta(minutes=10)
    ).update(status="pending")
    candidates = MediaStorageTask.objects.filter(
        status="pending", available_at__lte=now
    ).order_by("id")
    if task_id is not None:
        candidates = candidates.filter(pk=task_id)
    done = 0
    for pk in list(candidates.values_list("pk", flat=True)[:limit]):
        with transaction.atomic():
            task = MediaStorageTask.objects.select_for_update().filter(pk=pk).first()
            if task is None or task.status != "pending":
                continue
            task.status = "processing"
            task.attempts += 1
            task.save(update_fields=("status", "attempts", "updated_at"))
        try:
            if task.operation == "relocate":
                _relocate(task.payload)
            elif task.operation == "retire":
                _retire(task.payload)
            elif task.operation == "delete":
                delete_blob(blob_from_snapshot(task.payload))
            else:
                raise MediaOperationError(
                    "invalid_storage_task", "Unknown storage operation."
                )
        except Exception:
            # Do not log SDK exceptions: they may contain credentials or signed URLs.
            log.warning("Media storage task %s will be retried", task.pk)
            MediaStorageTask.objects.filter(pk=pk).update(
                status="pending",
                available_at=timezone.now()
                + timedelta(seconds=min(3600, 30 * 2 ** min(task.attempts, 7))),
            )
        else:
            MediaStorageTask.objects.filter(pk=pk).delete()
            done += 1
    return done
