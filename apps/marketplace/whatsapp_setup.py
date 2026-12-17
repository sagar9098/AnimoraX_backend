"""Restricted admin setup for WhatsApp. Read responses never contain the token."""

import json
import re
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.request import Request

from django.core.cache import cache
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import Throttled, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common.outbound import urlopen
from apps.engagement.delivery import NotificationDeliveryError, post_json
from apps.engagement.models import WhatsAppSettings
from apps.engagement.preferences import CATEGORIES
from apps.engagement.whatsapp import deliver_whatsapp, provider_config, token_cipher


class SetupSerializer(serializers.ModelSerializer):
    access_token = serializers.CharField(
        write_only=True, required=False, trim_whitespace=True, max_length=4096
    )

    class Meta:
        model = WhatsAppSettings
        fields = (
            "enabled",
            "phone_number_id",
            "graph_version",
            "templates",
            "access_token",
        )

    def validate_phone_number_id(self, value):
        if value and not re.fullmatch(r"[0-9]{1,40}", value):
            raise ValidationError("Enter the numeric Meta Phone Number ID.")
        return value

    def validate_graph_version(self, value):
        if not re.fullmatch(r"v[0-9]{1,3}\.0", value):
            raise ValidationError("Use a Graph API version such as v27.0.")
        return value

    def validate_templates(self, value):
        if not isinstance(value, dict) or any(
            key not in (*CATEGORIES, "default") for key in value
        ):
            raise ValidationError("Use supported customer preference categories.")
        for item in value.values():
            if not isinstance(item, dict) or set(item) - {
                "name",
                "language",
                "body_fields",
            }:
                raise ValidationError("Invalid template settings.")
            if not isinstance(item.get("name"), str) or not re.fullmatch(
                r"[a-z0-9_]{1,512}", item["name"]
            ):
                raise ValidationError("Enter the approved template name.")
            if not isinstance(item.get("language"), str) or not re.fullmatch(
                r"[a-z]{2,3}(?:_[A-Z]{2})?", item["language"]
            ):
                raise ValidationError("Enter a template language such as en_US.")
            fields = item.get("body_fields")
            if (
                not isinstance(fields, list)
                or len(fields) > 20
                or any(field not in ("subject", "body") for field in fields)
            ):
                raise ValidationError(
                    "Template parameters must be subject or body in approved order."
                )
        return value

    def validate(self, attrs):
        row = self.instance
        if attrs.get("enabled", row.enabled):
            if not attrs.get("phone_number_id", row.phone_number_id) or not attrs.get(
                "templates", row.templates
            ):
                raise ValidationError(
                    "Phone Number ID and at least one approved template are required."
                )
            if not attrs.get("access_token") and not row.encrypted_token:
                raise ValidationError(
                    "Access token is required before enabling WhatsApp."
                )
        return attrs

    def update(self, instance, validated_data):
        token = validated_data.pop("access_token", "")
        if token:
            instance.encrypted_token = token_cipher().encrypt(token.encode())
        return super().update(instance, validated_data)


class WhatsAppSetupView(APIView):
    permission_classes = (IsUnrestrictedAdmin,)

    def get(self, request):
        row = WhatsAppSettings.objects.filter(pk=1).first() or WhatsAppSettings()
        return Response(
            {
                "status": "success",
                "data": {
                    **SetupSerializer(row).data,
                    "token_configured": bool(row.encrypted_token),
                },
            }
        )

    def patch(self, request):
        with transaction.atomic():
            row, _ = WhatsAppSettings.objects.get_or_create(pk=1)
            row = WhatsAppSettings.objects.select_for_update().get(pk=1)
            form = SetupSerializer(row, data=request.data, partial=True)
            form.is_valid(raise_exception=True)
            form.save()
        return self.get(request)

    def post(self, request):
        action = request.data.get("action")
        if action not in ("verify", "test"):
            raise ValidationError("Choose verify or test.")
        if not cache.add(
            f"whatsapp-setup:{request.user.pk}:{action}", True, timeout=60
        ):
            raise Throttled(wait=60)
        try:
            stored = provider_config()
            if not stored or not stored[1]:
                raise ValidationError("Save your WhatsApp details first.")
            row, token = stored
            if action == "verify":
                req = Request(
                    f"https://graph.facebook.com/{row.graph_version}/{row.phone_number_id}?fields=id,display_phone_number,verified_name",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with urlopen(req, timeout=15) as response:
                    raw = response.read(65537)
                if len(raw) > 65536:
                    raise ValidationError("Provider response is too large.")
                result = json.loads(raw)
                if (
                    not isinstance(result, dict)
                    or str(result.get("id")) != row.phone_number_id
                ):
                    raise ValidationError("Meta did not confirm this Phone Number ID.")
                return Response(
                    {
                        "status": "success",
                        "data": {
                            "message": "Meta connection verified.",
                            "phone": result.get("display_phone_number", ""),
                            "name": result.get("verified_name", ""),
                        },
                    }
                )
            category = request.data.get("category", "recommendations")
            if category not in CATEGORIES:
                raise ValidationError("Select a supported category.")
            for field in ("phone", "subject", "body"):
                if (
                    not isinstance(request.data.get(field), str)
                    or not request.data[field].strip()
                    or len(request.data[field]) > 1024
                ):
                    raise ValidationError(f"Enter a valid {field}.")
            if request.data.get("consent") is not True:
                raise ValidationError(
                    "Confirm the test recipient has agreed to receive this message."
                )
            message = SimpleNamespace(
                user=SimpleNamespace(mobile_number=request.data["phone"]),
                template=SimpleNamespace(
                    code="admin-test", preference_category=category
                ),
                subject=request.data["subject"],
                body=request.data["body"],
            )
            result = deliver_whatsapp(message, transport=post_json)
            return Response(
                {
                    "status": "success",
                    "data": {
                        "message": (
                            "Test accepted by Meta; this is not a delivery receipt."
                        ),
                        "reference": result.provider_reference,
                    },
                }
            )
        except NotificationDeliveryError as error:
            raise ValidationError(f"WhatsApp: {error.safe_code}") from None
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            raise ValidationError(
                "Meta connection failed. Check saved credentials, "
                "permissions and network."
            ) from None
