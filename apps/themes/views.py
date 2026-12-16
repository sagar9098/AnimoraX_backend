from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from rest_framework.exceptions import APIException
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common.api_cache import cached_read

from .models import (
    Theme,
    ThemeAssignment,
    ThemePublication,
    ThemeTokenOverride,
    ThemeVersion,
)
from .serializers import (
    DuplicateThemeSerializer,
    PreviewCreateSerializer,
    PublishThemeSerializer,
    ThemeAssignmentSerializer,
    ThemeImportSerializer,
    ThemePreviewSerializer,
    ThemePublicationSerializer,
    ThemeResolveQuerySerializer,
    ThemeSerializer,
    ThemeTokenOverrideSerializer,
    ThemeVersionSerializer,
)
from .services import (
    create_preview,
    duplicate_theme,
    export_theme,
    import_theme,
    publish_theme,
    reset_version,
    resolve_preview,
    resolve_theme,
    rollback_theme,
)


class IsSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user and request.user.is_authenticated and request.user.is_superuser
        )


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(queryset, many=True)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {
                "status": "success",
                "data": self.get_serializer(self.get_object()).data,
            }
        )


def _service_error(error):
    detail = getattr(error, "message_dict", None) or getattr(error, "messages", None)
    raise ValidationError(detail or str(error)) from error


class ThemeGalleryView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = ()

    @extend_schema(responses={200: ThemeSerializer(many=True)})
    def get(self, request):
        themes = Theme.objects.filter(is_enabled=True).prefetch_related("versions")
        return Response(
            {
                "status": "success",
                "data": ThemeSerializer(themes, many=True).data,
            }
        )


@cached_read(get="themes")
class ThemeResolveView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = ()

    @extend_schema(
        parameters=[ThemeResolveQuerySerializer],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        serializer = ThemeResolveQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        try:
            payload = resolve_theme(**serializer.validated_data)
        except DjangoValidationError as error:
            _service_error(error)
        return Response({"status": "success", "data": payload})


class AdminThemeViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsSuperAdmin,)
    serializer_class = ThemeSerializer
    queryset = Theme.objects.prefetch_related("versions").all()

    @transaction.atomic
    def perform_destroy(self, instance):
        instance = Theme.objects.select_for_update().get(pk=instance.pk)
        if instance.is_builtin:
            raise ValidationError({"theme": "Built-in themes cannot be deleted."})
        try:
            super().perform_destroy(instance)
        except ProtectedError as error:
            conflict = APIException(
                "This theme is linked to assignments or publication history. Publish another theme for active use; retained themes cannot be deleted."
            )
            conflict.status_code = 409
            conflict.default_code = "theme_in_use"
            raise conflict from error

    @action(detail=True, methods=("post",))
    def duplicate(self, request, pk=None, **kwargs):
        serializer = DuplicateThemeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            theme, version = duplicate_theme(
                source=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except DjangoValidationError as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "theme": ThemeSerializer(theme).data,
                    "version": ThemeVersionSerializer(version).data,
                },
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=("get",))
    def export(self, request, pk=None, **kwargs):
        try:
            data = export_theme(self.get_object())
        except DjangoValidationError as error:
            _service_error(error)
        return Response({"status": "success", "data": data})

    @action(detail=False, methods=("post",), url_path="import")
    def import_configuration(self, request, **kwargs):
        serializer = ThemeImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            theme, version = import_theme(
                data=serializer.validated_data,
                actor=request.user,
            )
        except DjangoValidationError as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "theme": ThemeSerializer(theme).data,
                    "version": ThemeVersionSerializer(version).data,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class AdminThemeVersionViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsSuperAdmin,)
    serializer_class = ThemeVersionSerializer
    queryset = ThemeVersion.objects.select_related("theme").all()

    @action(detail=True, methods=("post",))
    def publish(self, request, pk=None, **kwargs):
        serializer = PublishThemeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            assignment, publication = publish_theme(
                version=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except DjangoValidationError as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "assignment": ThemeAssignmentSerializer(assignment).data,
                    "publication": ThemePublicationSerializer(publication).data,
                },
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=("post",))
    def preview(self, request, pk=None, **kwargs):
        serializer = PreviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        preview = create_preview(
            version=self.get_object(),
            actor=request.user,
            **serializer.validated_data,
        )
        return Response(
            {
                "status": "success",
                "data": ThemePreviewSerializer(preview).data,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=("post",), url_path="reset")
    def reset_to_defaults(self, request, pk=None, **kwargs):
        try:
            version = reset_version(self.get_object())
        except DjangoValidationError as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": ThemeVersionSerializer(version).data,
            }
        )


class AdminThemeTokenOverrideViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsSuperAdmin,)
    serializer_class = ThemeTokenOverrideSerializer
    queryset = ThemeTokenOverride.objects.select_related("version__theme").all()


class AdminThemeAssignmentViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSuperAdmin,)
    serializer_class = ThemeAssignmentSerializer
    queryset = ThemeAssignment.objects.select_related("version__theme").all()

    @action(detail=True, methods=("post",))
    def rollback(self, request, pk=None, **kwargs):
        try:
            assignment, publication = rollback_theme(
                assignment=self.get_object(), actor=request.user
            )
        except DjangoValidationError as error:
            _service_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "assignment": ThemeAssignmentSerializer(assignment).data,
                    "publication": ThemePublicationSerializer(publication).data,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class AdminThemePublicationViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSuperAdmin,)
    serializer_class = ThemePublicationSerializer
    queryset = ThemePublication.objects.select_related(
        "assignment", "version", "previous_version"
    ).all()


class AdminThemePreviewView(APIView):
    permission_classes = (IsSuperAdmin,)

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, preview_id):
        try:
            payload = resolve_preview(preview_id, actor=request.user)
        except DjangoValidationError as error:
            _service_error(error)
        return Response({"status": "success", "data": payload})
