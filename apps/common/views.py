import uuid

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connection
from django.http import FileResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.common import api_serializers as serializers

from .media import (
    MediaOperationError,
    accept_local_upload,
    can_access_media,
    complete_remote_upload,
    create_media_asset,
    issue_upload_target,
    local_asset_path,
    public_image_download_asset,
    remote_download_url,
)
from .models import MediaAsset
from .serializers import (
    HealthCheckResponseSerializer,
    MediaAssetSerializer,
    MediaIntentCreateSerializer,
    ReadinessResponseSerializer,
)


class HealthCheckView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = HealthCheckResponseSerializer

    def get(self, request):
        return Response(
            {
                "status": "ok",
                "data": {
                    "service": "animorax-api",
                },
            }
        )


class ReadinessCheckView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = ReadinessResponseSerializer

    def get(self, request):
        checks = {"database": "ok", "cache": "ok"}
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except Exception:
            checks["database"] = "unavailable"
        cache_key = f"readiness:{uuid.uuid4().hex}"
        try:
            cache.set(cache_key, "ok", timeout=10)
            if cache.get(cache_key) != "ok":
                checks["cache"] = "unavailable"
            cache.delete(cache_key)
            if getattr(cache, "using_fallback", False):
                checks["cache"] = "fallback"
        except Exception:
            checks["cache"] = "unavailable"
        ready = checks["database"] == "ok" and checks["cache"] in {"ok", "fallback"}
        return Response(
            {
                "status": "ok" if ready else "unavailable",
                "data": {"service": "animorax-api", **checks},
            },
            status=200 if ready else 503,
        )


def _raise_media_error(error):
    if isinstance(error, MediaOperationError):
        if error.unavailable:
            exception = APIException(error.message)
            exception.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            raise exception from error
        raise ValidationError(error.message) from error
    details = getattr(error, "message_dict", None) or error.messages
    raise ValidationError(details) from error


class MediaIntentView(APIView):
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "media_intent"

    @extend_schema(
        request=MediaIntentCreateSerializer,
        responses={201: OpenApiTypes.OBJECT},
        description="Create an asset and obtain its upload URL, method, and headers.",
    )
    def post(self, request):
        serializer = MediaIntentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            asset = create_media_asset(owner=request.user, **serializer.validated_data)
            target = issue_upload_target(asset)
        except (MediaOperationError, DjangoValidationError) as error:
            _raise_media_error(error)
        return Response(
            {
                "status": "success",
                "data": {**MediaAssetSerializer(asset).data, **target},
            },
            status=status.HTTP_201_CREATED,
        )


class MediaAssetDetailView(APIView):
    @extend_schema(
        responses=OpenApiTypes.OBJECT,
        description="Read the status of an upload owned by the authenticated user.",
    )
    def get(self, request, asset_id):
        asset = get_object_or_404(MediaAsset, pk=asset_id, owner=request.user)
        return Response({"status": "success", "data": MediaAssetSerializer(asset).data})


class MediaContentView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    parser_classes = (MultiPartParser,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "media_upload"

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                name="LocalMediaUpload", fields={"file": serializers.FileField()}
            )
        },
        parameters=[
            OpenApiParameter(
                "token", str, required=True, description="Token from the upload intent."
            )
        ],
        responses=OpenApiTypes.OBJECT,
        description="Send the file when using local media storage.",
    )
    def post(self, request, asset_id):
        asset = get_object_or_404(MediaAsset, pk=asset_id)
        if asset.storage_backend not in {"local", "s3", "cloudinary"}:
            raise ValidationError("Direct application uploads are disabled.")
        token = request.query_params.get("token", "")
        upload = request.FILES.get("file")
        if upload is None:
            raise ValidationError({"file": "An uploaded file is required."})
        try:
            asset = accept_local_upload(
                asset_id=asset_id,
                token=token,
                upload=upload,
            )
        except (MediaOperationError, DjangoValidationError) as error:
            _raise_media_error(error)
        return Response({"status": "success", "data": MediaAssetSerializer(asset).data})


class MediaCompleteView(APIView):
    @extend_schema(
        request=None,
        responses=OpenApiTypes.OBJECT,
        description="Complete an upload after sending the file to the storage gateway.",
    )
    def post(self, request, asset_id):
        asset = get_object_or_404(MediaAsset, pk=asset_id, owner=request.user)
        if asset.storage_backend != "custom_http":
            raise ValidationError("Remote completion is not enabled.")
        try:
            asset = complete_remote_upload(asset)
        except (MediaOperationError, DjangoValidationError) as error:
            _raise_media_error(error)
        return Response({"status": "success", "data": MediaAssetSerializer(asset).data})


class MediaDownloadView(APIView):
    permission_classes = (AllowAny,)

    def get_throttles(self):
        if public_image_download_asset(self.request) is not None:
            return []
        return super().get_throttles()

    @extend_schema(
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY, 302: None},
        description="Download a clean asset or receive a storage gateway redirect.",
    )
    def get(self, request, asset_id):
        asset = public_image_download_asset(request) or get_object_or_404(
            MediaAsset,
            pk=asset_id,
            status=MediaAsset.Status.CLEAN,
        )
        if not can_access_media(request.user, asset):
            raise PermissionDenied("You cannot access this media asset.")
        return download_media_asset(asset)


def download_media_asset(asset):
    if asset.storage_backend == "local":
        path = local_asset_path(asset)
        if not path.is_file():
            exception = APIException("The media file is unavailable.")
            exception.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            raise exception
        return FileResponse(
            path.open("rb"),
            content_type=asset.content_type,
            as_attachment=False,
            filename=asset.original_name,
        )
    try:
        response = HttpResponseRedirect(remote_download_url(asset))
        response["Cache-Control"] = "private, no-store"
        return response
    except MediaOperationError as error:
        _raise_media_error(error)
