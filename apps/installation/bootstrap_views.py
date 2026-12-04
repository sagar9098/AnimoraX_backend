from django.conf import settings
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from . import bootstrap
from .bootstrap_serializers import SetupSerializer


class HasSetupKey(BasePermission):
    def has_permission(self, request, view):
        if not settings.DEBUG and not request.is_secure():
            raise PermissionDenied("Use HTTPS for installation.")
        bootstrap.verify_key(request.headers.get("X-Installation-Key"))
        return True


class SetupBaseView(APIView):
    authentication_classes = ()
    permission_classes = (HasSetupKey,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response


class SetupStatusView(SetupBaseView):
    permission_classes = (AllowAny,)

    @extend_schema(responses=dict)
    def get(self, request):
        return Response({"status": "success", "data": {"available": bootstrap.available()}})


class SetupConfigurationView(SetupBaseView):
    @extend_schema(responses=dict, parameters=[OpenApiParameter("X-Installation-Key", str, OpenApiParameter.HEADER, required=True)])
    def get(self, request):
        return Response({"status": "success", "data": {"schema": bootstrap.configuration_schema(), "requirements": bootstrap.requirements()}})


class SetupCompleteView(SetupBaseView):
    @extend_schema(request=SetupSerializer, responses=dict, parameters=[OpenApiParameter("X-Installation-Key", str, OpenApiParameter.HEADER, required=True)])
    def post(self, request):
        serializer = SetupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = bootstrap.complete_setup(serializer.validated_data, request.headers.get("X-Installation-Key"))
        return Response({"status": "success", "data": data}, status=201)
