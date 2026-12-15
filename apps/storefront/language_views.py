from drf_spectacular.utils import extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin
from apps.common import api_serializers as serializers

from .locales import SUPPORTED_LOCALES
from .models import StorefrontLanguageSettings


class LanguageSettingsSerializer(serializers.Serializer):
    default_locale = serializers.ChoiceField(choices=SUPPORTED_LOCALES, required=False)
    enabled_locales = serializers.ListField(
        child=serializers.ChoiceField(choices=SUPPORTED_LOCALES),
        allow_empty=False,
        max_length=len(SUPPORTED_LOCALES),
    )

    def validate(self, attrs):
        current = StorefrontLanguageSettings.objects.filter(pk=1).first()
        enabled = attrs["enabled_locales"]
        default = attrs.get(
            "default_locale", current.default_locale if current else "en"
        )
        if default not in enabled:
            if "default_locale" in attrs:
                raise serializers.ValidationError(
                    {"default_locale": "Default language must be enabled."}
                )
            default = enabled[0]
        attrs["default_locale"] = default
        return attrs

    def validate_enabled_locales(self, values):
        chosen = set(values)
        return [code for code in SUPPORTED_LOCALES if code in chosen]


class PublicLanguageSettingsView(GenericAPIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = LanguageSettingsSerializer

    def get(self, request):
        settings = StorefrontLanguageSettings.objects.filter(pk=1).first()
        enabled = settings.enabled_locales if settings else []
        enabled = enabled or list(SUPPORTED_LOCALES)
        default = settings.default_locale if settings else "en"
        data = {
            "enabled_locales": enabled,
            "default_locale": default if default in enabled else enabled[0],
        }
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
