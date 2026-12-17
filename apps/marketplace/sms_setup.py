"""Admin-configured SMS, with explicit consent for an immediate test."""

import re
from types import SimpleNamespace

from django.core.cache import cache
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import Throttled, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common.outbound import validate_public_url
from apps.engagement.delivery import NotificationDeliveryError, post_json
from apps.engagement.models import SmsSettings
from apps.engagement.sms import deliver_sms, sms_config, twilio_request
from apps.engagement.whatsapp import token_cipher


class SmsSetupSerializer(serializers.ModelSerializer):
    access_token = serializers.CharField(
        write_only=True, required=False, max_length=4096
    )
    token_configured = serializers.SerializerMethodField()

    class Meta:
        model = SmsSettings
        fields = (
            "enabled",
            "provider",
            "account_sid",
            "sender",
            "messaging_service_sid",
            "endpoint",
            "access_token",
            "token_configured",
        )

    def get_token_configured(self, obj):
        return bool(obj.encrypted_token)

    def validate_endpoint(self, value):
        if value:
            try:
                validate_public_url(value)
            except ValueError as error:
                raise ValidationError(str(error)) from None
        return value

    def validate(self, attrs):
        def field(key):
            return attrs.get(key, getattr(self.instance, key))

        if field("enabled"):
            if not attrs.get("access_token") and not self.instance.encrypted_token:
                raise ValidationError("Enter the provider access token.")
            if field("provider") == "twilio":
                if not re.fullmatch(r"AC[0-9a-fA-F]{32}", field("account_sid")):
                    raise ValidationError("Enter a valid Twilio Account SID.")
                if field("messaging_service_sid"):
                    if not re.fullmatch(
                        r"MG[0-9a-fA-F]{32}", field("messaging_service_sid")
                    ):
                        raise ValidationError("Enter a valid Messaging Service SID.")
                elif not re.fullmatch(r"\+[1-9][0-9]{7,14}", field("sender")):
                    raise ValidationError(
                        "Enter a Twilio sender with country code "
                        "or Messaging Service SID."
                    )
            elif not field("endpoint"):
                raise ValidationError("Enter the HTTPS bridge endpoint.")
        return attrs

    def update(self, instance, validated_data):
        token = validated_data.pop("access_token", "")
        if token:
            instance.encrypted_token = token_cipher().encrypt(token.encode())
        return super().update(instance, validated_data)


class SmsSetupView(APIView):
    permission_classes = (IsUnrestrictedAdmin,)

    def get(self, request):
        row = SmsSettings.objects.filter(pk=1).first() or SmsSettings()
        return Response({"status": "success", "data": SmsSetupSerializer(row).data})

    def patch(self, request):
        with transaction.atomic():
            SmsSettings.objects.get_or_create(pk=1)
            row = SmsSettings.objects.select_for_update().get(pk=1)
            form = SmsSetupSerializer(row, data=request.data, partial=True)
            form.is_valid(raise_exception=True)
            form.save()
        return self.get(request)

    def post(self, request):
        action = request.data.get("action")
        if action not in ("verify", "test"):
            raise ValidationError("Choose verify or test.")
        if not cache.add(f"sms-setup:{request.user.pk}:{action}", True, timeout=60):
            raise Throttled(wait=60)
        try:
            stored = sms_config()
            if not stored or not stored[1] or not stored[0].enabled:
                raise ValidationError("Save and enable SMS first.")
            row, token = stored
            if action == "verify":
                if row.provider != "twilio":
                    raise ValidationError(
                        "For custom bridges use the consented test-send check."
                    )
                result = twilio_request(row, token)
                if (
                    result.get("sid") != row.account_sid
                    or result.get("status") != "active"
                ):
                    raise ValidationError(
                        "Twilio account is not active or credentials do not match."
                    )
                return Response(
                    {
                        "status": "success",
                        "data": {"message": "Twilio account verified."},
                    }
                )
            phone, body = request.data.get("phone"), request.data.get("body")
            if (
                not isinstance(phone, str)
                or len(phone) > 40
                or not isinstance(body, str)
                or not body.strip()
                or len(body) > 1600
            ):
                raise ValidationError(
                    "Enter a recipient and message (maximum 1600 characters)."
                )
            if request.data.get("consent") is not True:
                raise ValidationError(
                    "Confirm the test recipient agreed to receive this SMS."
                )
            result = deliver_sms(
                SimpleNamespace(
                    user=SimpleNamespace(mobile_number=phone),
                    body=body,
                    subject="SMS test",
                    context={},
                ),
                transport=post_json,
            )
            return Response(
                {
                    "status": "success",
                    "data": {
                        "message": (
                            "SMS accepted by provider; delivery is not yet confirmed."
                        ),
                        "reference": result.provider_reference,
                    },
                }
            )
        except NotificationDeliveryError as error:
            raise ValidationError(f"SMS: {error.safe_code}") from None
