from drf_spectacular.utils import extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin
from apps.common import api_serializers as serializers

from .locales import SUPPORTED_LOCALES
from .models import StorefrontLanguageSettings


class LanguageSettingsSerializer(serializers.Serializer):
    enabled_locales = serializers.ListField(
        child=serializers.ChoiceField(choices=SUPPORTED_LOCALES),
        allow_empty=False,
        max_length=len(SUPPORTED_LOCALES),
    )

    def validate_enabled_locales(self, values):
        chosen = set(values)
        return [code for code in SUPPORTED_LOCALES if code in chosen]


class PublicLanguageSettingsView(GenericAPIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = LanguageSettingsSerializer

    def get(self, request):
        enabled = (
            StorefrontLanguageSettings.objects.filter(pk=1)
            .values_list("enabled_locales", flat=True)
            .first()
        )
        data = {"enabled_locales": enabled or list(SUPPORTED_LOCALES)}
        return Response({"status": "success", "data": data})


class AdminLanguageSettingsView(GenericAPIView):
    permission_classes = (IsAdmin,)
    serializer_class = LanguageSettingsSerializer

    @extend_schema(description="Choose the languages available to storefront visitors.")
    def patch(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        StorefrontLanguageSettings.objects.update_or_create(
            pk=1, defaults=serializer.validated_data
        )
        return Response({"status": "success", "data": serializer.validated_data})
