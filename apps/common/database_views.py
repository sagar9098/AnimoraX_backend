import logging

from django.conf import settings
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.permissions import IsSuperAdmin
from apps.common import api_serializers as serializers

from .database_archives import (
    backup_root,
    create_export,
    native_binary,
    package_path,
    restore_verified,
    stage_import,
)
from .database_backup import (
    database_config,
    dump_tool,
    restore_tool,
    validate_restore_target,
)
from .management.commands.backup_database import sha256_file
from .models import DatabaseArchive

log = logging.getLogger(__name__)


def archive_summary(archive):
    return {
        "id": str(archive.pk),
        "status": archive.status,
        "created_at": archive.created_at,
        "expires_at": archive.expires_at,
        "target_database": archive.target_database,
        "backup_created_at": archive.manifest.get("created_at"),
        "table_count": archive.manifest.get("table_count"),
        "sql_size": archive.manifest.get("size"),
        "sha256": archive.manifest.get("sha256"),
        "download_path": f"/api/backend/admin/database/{archive.pk}/download/"
        if archive.status == "exported" and archive.expires_at > timezone.now()
        else None,
    }


class PasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(
        max_length=1024, trim_whitespace=False, write_only=True
    )

    def validate_current_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError(
                "Enter your current administrator password."
            )
        return value


class ImportVerificationSerializer(serializers.Serializer):
    backup = serializers.FileField()
    target_database = serializers.RegexField(r"^[A-Za-z0-9_]{1,64}$", max_length=64)


class RestoreSerializer(PasswordSerializer):
    archive_id = serializers.UUIDField()
    confirmation = serializers.CharField(max_length=80)


class DatabaseAdminView(APIView):
    permission_classes = (IsSuperAdmin,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "database_management"

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if settings.READ_ONLY_DEMO and request.method not in {"GET", "HEAD", "OPTIONS"}:
            raise PermissionDenied(
                "Database changes and exports are disabled in read-only demo mode."
            )

    def handle_exception(self, error):
        if isinstance(error, CommandError):
            error = ValidationError(str(error))
        elif isinstance(error, (OSError, DatabaseError)):
            # Never expose native client stderr, filesystem paths, SQL or credentials.
            log.warning("Admin database operation failed (%s)", type(error).__name__)
            error = ValidationError(
                "The database operation failed. The live database was not overwritten. "
                "Check server permissions and the destination before retrying."
            )
        return super().handle_exception(error)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class DatabaseStatusView(DatabaseAdminView):
    def get(self, request):
        clients = {}
        config = database_config()
        for name in (restore_tool(config), dump_tool(config)):
            try:
                native_binary(name)
            except CommandError:
                clients[name] = False
            else:
                clients[name] = True
        return Response(
            {
                "status": "success",
                "data": {
                    "database": database_config()["NAME"],
                    "engine": config["ENGINE"],
                    "clients": clients,
                    "read_only_demo": settings.READ_ONLY_DEMO,
                    "max_backup_bytes": settings.DATABASE_BACKUP_MAX_BYTES,
                    "operation_timeout_seconds": (
                        settings.DATABASE_BACKUP_TIMEOUT_SECONDS
                    ),
                    "archives": [
                        archive_summary(item)
                        for item in DatabaseArchive.objects.filter(
                            owner=request.user
                        ).order_by("-created_at")[:20]
                    ],
                },
            }
        )


class DatabaseExportView(DatabaseAdminView):
    def post(self, request):
        serializer = PasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        archive = create_export(request.user)
        return Response(
            {"status": "success", "data": archive_summary(archive)}, status=201
        )


class DatabaseVerifyView(DatabaseAdminView):
    parser_classes = (MultiPartParser,)

    def post(self, request):
        serializer = ImportVerificationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        target = serializer.validated_data["target_database"]
        validate_restore_target(target)
        native_binary(restore_tool(database_config()))
        backup_root()
        archive = stage_import(request.user, serializer.validated_data["backup"])
        archive.target_database = target
        archive.save(update_fields=("target_database",))
        return Response({"status": "success", "data": archive_summary(archive)})


class DatabaseRestoreView(DatabaseAdminView):
    def post(self, request):
        serializer = RestoreSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        archive = get_object_or_404(
            DatabaseArchive,
            pk=serializer.validated_data["archive_id"],
            owner=request.user,
        )
        if (
            serializer.validated_data["confirmation"]
            != f"RESTORE {archive.target_database}"
        ):
            raise ValidationError(
                {
                    "confirmation": "Type RESTORE followed by "
                    "the verified target database name."
                }
            )
        archive = restore_verified(archive, archive.target_database)
        return Response({"status": "success", "data": archive_summary(archive)})


class DatabaseDownloadView(DatabaseAdminView):
    def get(self, request, archive_id):
        if settings.READ_ONLY_DEMO:
            raise PermissionDenied(
                "Database exports are disabled in read-only demo mode."
            )
        archive = get_object_or_404(
            DatabaseArchive,
            pk=archive_id,
            owner=request.user,
            status="exported",
            expires_at__gt=timezone.now(),
        )
        file = package_path(archive.pk)
        if not file.is_file() or sha256_file(file) != archive.package_sha256:
            raise ValidationError(
                "The backup is unavailable or its integrity check failed. "
                "Create a new export."
            )
        return FileResponse(
            file.open("rb"),
            content_type="application/zip",
            as_attachment=True,
            filename=f"animorax-database-{archive.pk}.zip",
        )
