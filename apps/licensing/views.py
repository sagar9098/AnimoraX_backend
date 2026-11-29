from django.http import HttpResponseRedirect
from django.urls import reverse
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import IsAdmin
from apps.catalogue.pagination import CataloguePageNumberPagination

from .domains import request_ip
from .exceptions import (
    LicenseConfigurationError,
    LicenseEntitlementError,
    LicenseError,
)
from .models import (
    LicenseActivation,
    LicenseAuditEvent,
    LicenseProduct,
    LicenseRelease,
)
from .serializers import (
    ActivateLicenseSerializer,
    LicenseActivationAdminSerializer,
    LicenseAuditSerializer,
    LicenseProductSerializer,
    LicenseReleaseSerializer,
    ReleaseCheckSerializer,
    TokenBoundSerializer,
    TransferLicenseSerializer,
    ValidateLicenseSerializer,
)
from .services import (
    activate_license,
    check_release,
    deactivate_license,
    record_rejection,
    resolve_download,
    transfer_license,
    validate_license,
)


def _license_error(error):
    if isinstance(error, LicenseConfigurationError):
        exception = APIException("The license service is temporarily unavailable.")
        exception.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        raise exception from error
    if isinstance(error, LicenseEntitlementError):
        raise ValidationError({"entitlement": str(error)}) from error
    raise ValidationError({"license": str(error)}) from error


class PublicLicenseView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)


class ActivateLicenseView(PublicLicenseView):
    throttle_scope = "licence_activate"

    @extend_schema(
        request=ActivateLicenseSerializer,
        responses={200: dict, 201: dict},
    )
    def post(self, request):
        serializer = ActivateLicenseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            activation, token, created = activate_license(
                **serializer.validated_data,
                ip=request_ip(request),
            )
        except LicenseError as error:
            record_rejection(
                purchase_code=serializer.validated_data["purchase_code"],
                domain=serializer.validated_data["domain"],
                installation_id=serializer.validated_data["installation_id"],
                ip=request_ip(request),
                error=error,
            )
            _license_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "activation_id": activation.id,
                    "token": token,
                    "domain": activation.domain,
                    "environment": activation.environment,
                    "grace_expires_at": activation.grace_expires_at,
                },
            },
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )


class ValidateLicenseView(PublicLicenseView):
    throttle_scope = "licence_validate"

    @extend_schema(request=ValidateLicenseSerializer, responses={200: dict})
    def post(self, request):
        serializer = ValidateLicenseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            activation, token = validate_license(
                **serializer.validated_data,
                ip=request_ip(request),
            )
        except LicenseError as error:
            _license_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "valid": True,
                    "token": token,
                    "domain": activation.domain,
                    "grace_expires_at": activation.grace_expires_at,
                },
            }
        )


class DeactivateLicenseView(PublicLicenseView):
    throttle_scope = "licence_validate"

    @extend_schema(request=TokenBoundSerializer, responses={200: dict})
    def post(self, request):
        serializer = TokenBoundSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            activation = deactivate_license(
                **serializer.validated_data,
                ip=request_ip(request),
            )
        except LicenseError as error:
            _license_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "deactivated": True,
                    "activation_id": activation.id,
                },
            }
        )


class TransferLicenseView(PublicLicenseView):
    throttle_scope = "licence_activate"

    @extend_schema(request=TransferLicenseSerializer, responses={200: dict})
    def post(self, request):
        serializer = TransferLicenseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            activation, token = transfer_license(
                **serializer.validated_data,
                ip=request_ip(request),
            )
        except (LicenseError, ValueError) as error:
            if isinstance(error, ValueError):
                raise ValidationError(
                    {"new_installation_id": "Invalid installation ID."}
                ) from error
            _license_error(error)
        return Response(
            {
                "status": "success",
                "data": {
                    "activation_id": activation.id,
                    "token": token,
                    "domain": activation.domain,
                },
            }
        )


class ReleaseCheckView(PublicLicenseView):
    throttle_scope = "licence_validate"

    @extend_schema(request=ReleaseCheckSerializer, responses={200: dict})
    def post(self, request):
        serializer = ReleaseCheckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            release, signed = check_release(
                **serializer.validated_data,
                ip=request_ip(request),
            )
        except LicenseError as error:
            _license_error(error)
        data = {"update_available": bool(release)}
        if release:
            path = reverse("licensing:release-download", kwargs={"signed": signed})
            data.update(
                {
                    "version": release.version,
                    "sha256": release.sha256,
                    "release_notes": release.release_notes,
                    "download_url": request.build_absolute_uri(path),
                }
            )
        return Response({"status": "success", "data": data})


class ReleaseDownloadView(PublicLicenseView):
    throttle_scope = "licence_validate"

    @extend_schema(exclude=True)
    def get(self, request, signed):
        try:
            release = resolve_download(signed, ip=request_ip(request))
        except LicenseError as error:
            _license_error(error)
        return HttpResponseRedirect(release.download_url)


class AdminLicensingResponseMixin:
    pagination_class = CataloguePageNumberPagination

    def finalize_response(self, request, response, *args, **kwargs):
        if isinstance(response, Response) and response.status_code in (200, 201):
            data = response.data
            if not (isinstance(data, dict) and data.get("status") == "success"):
                response.data = {"status": "success", "data": data}
        return super().finalize_response(request, response, *args, **kwargs)


class AdminLicenseProductViewSet(AdminLicensingResponseMixin, ModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = LicenseProductSerializer
    queryset = LicenseProduct.objects.all()


class AdminLicenseReleaseViewSet(AdminLicensingResponseMixin, ModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = LicenseReleaseSerializer
    queryset = LicenseRelease.objects.select_related("product").all()


class AdminLicenseActivationViewSet(AdminLicensingResponseMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = LicenseActivationAdminSerializer
    queryset = LicenseActivation.objects.select_related("purchase__product").all()


class AdminLicenseAuditViewSet(AdminLicensingResponseMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = LicenseAuditSerializer
    queryset = LicenseAuditEvent.objects.all()
