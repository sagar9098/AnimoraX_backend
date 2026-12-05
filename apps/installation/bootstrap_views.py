from drf_spectacular.utils import extend_schema
from rest_framework.parsers import JSONParser
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import bootstrap
from .bootstrap_serializers import SetupSerializer


class IsFreshInstallation(BasePermission):
    def has_permission(self, request, view):
        bootstrap.require_open()
        return True


class SetupBaseView(APIView):
    authentication_classes = ()
    permission_classes = (IsFreshInstallation,)
    parser_classes = (JSONParser,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "installation"

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response


class SetupStatusView(SetupBaseView):
    @extend_schema(responses=dict)
    def get(self, request):
        return Response({"status": "success", "data": {"available": bootstrap.available()}})


class SetupConfigurationView(SetupBaseView):
    @extend_schema(responses=dict)
    def get(self, request):
        return Response({"status": "success", "data": {"schema": bootstrap.configuration_schema()}})


class SetupCompleteView(SetupBaseView):
    throttle_scope = "installation_complete"

    @extend_schema(request=SetupSerializer, responses=dict)
    def post(self, request):
        serializer = SetupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = bootstrap.complete_setup(serializer.validated_data)
        return Response({"status": "success", "data": data}, status=201)
