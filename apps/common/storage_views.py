import hashlib
import ipaddress
import json
import re
import uuid
from types import SimpleNamespace

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers

from .media_errors import MediaOperationError
from .media_storage import (
    credentials,
    delete_blob,
    encrypt_credentials,
    read_blob,
    save_blob,
    snapshot,
)
from .models import (
    MediaStorageAccount,
    MediaStorageSettings,
    MediaStorageTask,
)
from .storage_tasks import enqueue


class StorageConfigurationSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=("s3", "cloudinary"))
    account_id = serializers.UUIDField(required=False, allow_null=True)
    options = serializers.DictField(
        child=serializers.CharField(max_length=200, allow_blank=True)
    )
    credentials = serializers.DictField(
        child=serializers.CharField(max_length=4096, allow_blank=True),
        required=False,
        write_only=True,
    )

    def validate(self, attrs):
        provider = attrs["provider"]
        options = attrs["options"]
        allowed = {"bucket", "region"} if provider == "s3" else {"cloud_name"}
        if set(options) != allowed or any(not options[key].strip() for key in allowed):
            raise serializers.ValidationError(
                {"options": "Supply only the required storage location fields."}
            )
        if provider == "s3":
            bucket = options["bucket"]
            if (
                not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
                or ".." in bucket
            ):
                raise serializers.ValidationError(
                    {"options": "Enter a valid S3 bucket name."}
                )
            try:
                ipaddress.ip_address(bucket)
            except ValueError:
                pass
            else:
                raise serializers.ValidationError(
                    {"options": "A bucket name cannot be an IP address."}
                )
            if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+){1,4}-[0-9]+", options["region"]):
                raise serializers.ValidationError(
                    {"options": "Enter an AWS region, for example ap-south-1."}
                )
        elif not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", options["cloud_name"]):
            raise serializers.ValidationError(
                {"options": "Enter a valid Cloudinary cloud name."}
            )
        secret_fields = (
            {"access_key_id", "secret_access_key", "session_token"}
            if provider == "s3"
            else {"api_key", "api_secret"}
        )
        supplied = attrs.get("credentials", {})
        if set(supplied) - secret_fields:
            raise serializers.ValidationError(
                {"credentials": "Unknown credential field."}
            )
        previous = {}
        if attrs.get("account_id"):
            account = MediaStorageAccount.objects.filter(
                pk=attrs["account_id"], provider=provider
            ).first()
            if account is None:
                raise serializers.ValidationError(
                    {"account_id": "Choose an existing account for this provider."}
                )
            previous = credentials(account)
        secret = {
            **previous,
            **{key: value for key, value in supplied.items() if value},
        }
        if (
            provider == "s3"
            and "session_token" in supplied
            and not supplied["session_token"]
        ):
            secret.pop("session_token", None)
        required = secret_fields - {"session_token"}
        if any(not secret.get(key) for key in required):
            raise serializers.ValidationError(
                {"credentials": "Enter all required credentials before saving."}
            )
        attrs["credentials"] = secret
        return attrs


class StorageDefaultSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(choices=("local", "s3", "cloudinary"))
    account_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs):
        if attrs["provider"] == "local":
            if attrs.get("account_id"):
                raise serializers.ValidationError(
                    {"account_id": "Local storage does not use an account."}
                )
        elif not MediaStorageAccount.objects.filter(
            pk=attrs.get("account_id"), provider=attrs["provider"]
        ).exists():
            raise serializers.ValidationError(
                {"account_id": "Save credentials for this provider first."}
            )
        if settings.MEDIA_SCANNER_BACKEND == "custom_http":
            raise serializers.ValidationError(
                "Configure MEDIA_SCANNER_BACKEND=clamav (recommended) "
                "or none before using "
                "native storage in this installation."
            )
        return attrs


def storage_status():
    config, _ = MediaStorageSettings.objects.get_or_create(
        pk=1, defaults={"default_backend": settings.MEDIA_STORAGE_BACKEND}
    )
    accounts = [
        {
            "id": str(item.pk),
            "provider": item.provider,
            "options": item.options,
            "has_credentials": bool(item.encrypted_credentials),
        }
        for item in MediaStorageAccount.objects.order_by("-updated_at")
    ]
    return {
        "default_provider": config.default_backend,
        "default_account_id": str(config.default_account_id)
        if config.default_account_id
        else None,
        "accounts": accounts,
        "queued_operations": MediaStorageTask.objects.count(),
    }


def _verify_account(account):
    content = b"AnimoraX private storage connection check\n"
    probe = SimpleNamespace(
        id=uuid.uuid4(),
        storage_backend=account.provider,
        storage_account_id=account.pk,
        storage_key=f"_connection_check/{uuid.uuid4().hex}.txt",
        storage_metadata={},
        original_name="connection-check.txt",
        content_type="text/plain",
        expected_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    written = False
    try:
        probe.storage_metadata = save_blob(
            probe,
            SimpleUploadedFile(
                probe.original_name, content, content_type=probe.content_type
            ),
        )
        written = True
        read_blob(probe)
    finally:
        if written:
            try:
                delete_blob(probe)
            except MediaOperationError:
                enqueue("delete", snapshot(probe))
                raise


class AdminStorageView(APIView):
    permission_classes = (IsUnrestrictedAdmin,)

    def handle_exception(self, exc):
        if isinstance(exc, MediaOperationError):
            error = APIException(exc.message)
            error.status_code = 503 if exc.unavailable else 400
            exc = error
        return super().handle_exception(exc)

    def get(self, request):
        return Response(
            {"status": "success", "data": storage_status()},
            headers={"Cache-Control": "no-store"},
        )

    def post(self, request):
        serializer = StorageConfigurationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        identity = hashlib.sha256(
            json.dumps([values["provider"], values["options"]], sort_keys=True).encode()
        ).hexdigest()
        with transaction.atomic():
            # Rotate keys at the same location; retain accounts for older locations.
            previous = (
                MediaStorageAccount.objects.select_for_update()
                .filter(location=identity)
                .first()
            )
            changed = (
                previous is not None and credentials(previous) != values["credentials"]
            )
            account, _ = MediaStorageAccount.objects.update_or_create(
                location=identity,
                defaults={
                    "provider": values["provider"],
                    "options": values["options"],
                    "encrypted_credentials": encrypt_credentials(values["credentials"]),
                },
            )
            if changed:
                _verify_account(account)
        return Response(
            {
                "status": "success",
                "data": {**storage_status(), "saved_account_id": str(account.pk)},
            }
        )

    def patch(self, request):
        serializer = StorageDefaultSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            if values.get("account_id"):
                _verify_account(
                    MediaStorageAccount.objects.get(pk=values["account_id"])
                )
        except (MediaOperationError, OSError) as error:
            from .views import _raise_media_error

            if isinstance(error, OSError):
                error = MediaOperationError(
                    "storage_read_failed",
                    "Storage connection verification failed.",
                    unavailable=True,
                )
            _raise_media_error(error)
        with transaction.atomic():
            MediaStorageSettings.objects.get_or_create(pk=1)
            config = MediaStorageSettings.objects.select_for_update().get(pk=1)
            config.default_backend = values["provider"]
            config.default_account_id = values.get("account_id")
            config.save(update_fields=("default_backend", "default_account"))
        return Response({"status": "success", "data": storage_status()})
