import os
import re
from urllib.parse import urlparse

from django.db import transaction
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers

from .ai import integration_settings
from .api import EnvelopeMixin
from .models import IntegrationSettings


class IntegrationSerializer(serializers.ModelSerializer):
    class Meta:
        model = IntegrationSettings
        exclude = ("id",)
        read_only_fields = ("updated_at",)

    def validate(self, attrs):
        if attrs.get(
            "recaptcha_enabled", getattr(self.instance, "recaptcha_enabled", False)
        ):
            for field in ("recaptcha_site_key", "recaptcha_hostname"):
                if not attrs.get(field, getattr(self.instance, field, "")):
                    raise serializers.ValidationError(
                        {field: "Required when bot protection is enabled."}
                    )
        for provider in ("facebook", "apple"):
            field = f"{provider}_redirect_uri"
            uri = attrs.get(field)
            if uri:
                parsed = urlparse(uri)
                local = (
                    provider != "apple"
                    and parsed.scheme == "http"
                    and parsed.hostname in {"localhost", "127.0.0.1"}
                )
                if not (
                    parsed.hostname
                    and not parsed.username
                    and (parsed.scheme == "https" or local)
                    and parsed.path == f"/api/auth/{provider}/callback"
                    and not parsed.query
                    and not parsed.fragment
                ):
                    raise serializers.ValidationError(
                        {field: "Enter the store's HTTPS social callback URL."}
                    )
        project = attrs.get("firebase_project_id")
        if project and not re.fullmatch(r"[a-z][a-z0-9-]{3,98}[a-z0-9]", project):
            raise serializers.ValidationError(
                {"firebase_project_id": "Enter a valid Firebase project ID."}
            )
        enabled = attrs.get(
            "push_enabled", getattr(self.instance, "push_enabled", False)
        )
        if enabled:
            for field in (
                "firebase_project_id",
                "firebase_api_key",
                "firebase_app_id",
                "firebase_sender_id",
                "firebase_vapid_key",
            ):
                if not attrs.get(field, getattr(self.instance, field, "")):
                    raise serializers.ValidationError(
                        {field: "Required when web push is enabled."}
                    )
        for name, value in attrs.items():
            if name.endswith("_env_var") and not re.fullmatch(
                r"[A-Z][A-Z0-9_]{2,127}", value
            ):
                raise serializers.ValidationError(
                    {
                        name: (
                            "Enter an environment-variable name, "
                            "never a credential value."
                        )
                    }
                )
        uri = attrs.get("google_redirect_uri")
        if uri:
            parsed = urlparse(uri)
            if not (
                (
                    parsed.scheme == "https"
                    or (
                        parsed.scheme == "http"
                        and parsed.hostname in {"localhost", "127.0.0.1"}
                    )
                )
                and parsed.path == "/api/auth/google/callback"
            ):
                raise serializers.ValidationError(
                    {
                        "google_redirect_uri": (
                            "Use your store's HTTPS /api/auth/google/callback URL "
                            "(localhost HTTP is allowed)."
                        )
                    }
                )
        return attrs


class IntegrationView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = IntegrationSerializer

    def get(self, request):
        return Response(self.get_serializer(integration_settings()).data)

    def patch(self, request):
        with transaction.atomic():
            config = IntegrationSettings.objects.select_for_update().get(
                pk=integration_settings().pk
            )
            serializer = self.get_serializer(config, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return Response(serializer.data)


class IntegrationStatusView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = IntegrationSerializer

    def get(self, request):
        config = integration_settings()
        ai_configured = bool(config.ai_model and os.getenv(config.ai_key_env_var))
        return Response(
            {
                "shopping_ai": config.ai_customer_enabled and ai_configured,
                "seller_ai": config.ai_seller_enabled and ai_configured,
                "google_login": bool(
                    config.google_login_enabled
                    and config.google_redirect_uri
                    and os.getenv(config.google_client_id_env_var)
                    and os.getenv(config.google_client_secret_env_var)
                ),
                "facebook_login": bool(
                    config.facebook_login_enabled
                    and config.facebook_redirect_uri
                    and os.getenv(config.facebook_client_id_env_var)
                    and os.getenv(config.facebook_client_secret_env_var)
                ),
                "apple_login": bool(
                    config.apple_login_enabled
                    and config.apple_redirect_uri
                    and all(
                        os.getenv(getattr(config, field))
                        for field in (
                            "apple_client_id_env_var",
                            "apple_team_id_env_var",
                            "apple_key_id_env_var",
                            "apple_private_key_env_var",
                        )
                    )
                ),
                "recaptcha": {
                    "enabled": config.recaptcha_enabled,
                    "site_key": config.recaptcha_site_key
                    if config.recaptcha_enabled
                    else "",
                },
            },
            headers={"Cache-Control": "no-store"},
        )
