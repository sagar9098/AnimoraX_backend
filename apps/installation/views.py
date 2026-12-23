import re

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsAdmin
from apps.common import api_serializers as serializers

from . import services
from .client import LicenceServerError, LicenceServerUnavailable
from .enforcement import enforcement_enabled, is_licensed
from .models import InitialSetup, InstallationLicence


class LicencePlatformsView(APIView):
    permission_classes = (IsAdmin,)

    def get(self, request):
        from .client import call
        try:
            return Response({"status": "success", "data": call("platforms", {})})
        except LicenceServerError as error:
            return Response({"status": "error", "message": str(error)}, status=503)


class ActivateSerializer(serializers.Serializer):
    platform_code = serializers.SlugField(max_length=64, default="envato")
    purchase_code = serializers.CharField(
        max_length=64,
        write_only=True,
    )
    customer_email = serializers.EmailField()
    domain = serializers.CharField(max_length=253)
    environment = serializers.ChoiceField(
        choices=InstallationLicence.Environment.choices,
        default=InstallationLicence.Environment.PRODUCTION,
    )

    def validate(self, attrs):
        pattern = (
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
            r"-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
        )
        if attrs["platform_code"] == "gumroad":
            pattern = f"(?:{pattern}|[0-9a-fA-F]{{8}}(?:-[0-9a-fA-F]{{8}}){{3}})"
        if not re.fullmatch(pattern, attrs["purchase_code"].strip()):
            raise serializers.ValidationError({
                "purchase_code": (
                    "Enter a valid licence code for the selected purchase platform."
                )
            })
        return attrs


def _failure(error):
    code = (
        status.HTTP_503_SERVICE_UNAVAILABLE
        if isinstance(error, LicenceServerUnavailable)
        else status.HTTP_400_BAD_REQUEST
    )
    return Response(
        {
            "status": "error",
            "error": {"code": "licence_error", "details": {"licence": str(error)}},
        },
        status=code,
    )


def _ok(data, code=status.HTTP_200_OK):
    return Response({"status": "success", "data": data}, status=code)


class PublicLicenceStateView(APIView):
    """Tell the storefront whether to show the activation lock screen."""

    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(responses=dict)
    def get(self, request):
        return _ok(
            {
                "activated": is_licensed(),
                "enforced": enforcement_enabled(),
            }
        )


class LicenceView(APIView):
    """Show this installation's licence. Re-validates online when stale."""

    permission_classes = (IsAdmin,)

    @extend_schema(responses=dict)
    def get(self, request):
        licence = services.refresh()
        return _ok(services.licence_status(licence))


class SetupSummaryView(APIView):
    permission_classes = (IsAdmin,)

    @extend_schema(responses=dict)
    def get(self, request):
        receipt = InitialSetup.objects.filter(pk=1).first()
        return _ok(
            {
                "completed": bool(receipt),
                "configuration": receipt.configuration if receipt else {},
            }
        )


class LicenceActivateView(APIView):
    permission_classes = (IsAdmin,)

    @extend_schema(request=ActivateSerializer, responses=dict)
    def post(self, request):
        serializer = ActivateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            licence = services.activate(**serializer.validated_data)
        except LicenceServerError as error:
            return _failure(error)
        return _ok(services.licence_status(licence), status.HTTP_201_CREATED)


class LicenceRefreshView(APIView):
    permission_classes = (IsAdmin,)

    @extend_schema(request=None, responses=dict)
    def post(self, request):
        licence = services.refresh(force=True)
        return _ok(services.licence_status(licence))


class LicenceDeactivateView(APIView):
    permission_classes = (IsAdmin,)

    @extend_schema(request=None, responses=dict)
    def post(self, request):
        try:
            licence = services.deactivate()
        except LicenceServerError as error:
            return _failure(error)
        return _ok(services.licence_status(licence))


class LicenceUpdateLinkView(APIView):
    permission_classes = (IsAdmin,)

    @extend_schema(request=None, responses=dict)
    def post(self, request):
        try:
            data = services.update_download_link()
        except LicenceServerError as error:
            return _failure(error)
        return _ok(
            {
                "version": data.get("version"),
                "sha256": data.get("sha256"),
                "download_url": data.get("download_url"),
            }
        )
