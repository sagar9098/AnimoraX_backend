"""FCM HTTP v1 delivery. Service account keys remain on the Django server."""

import base64
import hashlib
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from django.core.cache import cache
from django.db import transaction
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from apps.common import api_serializers as serializers
from apps.common.outbound import urlopen
from apps.engagement.delivery import (
    NotificationDeliveryError,
    NotificationDeliveryResult,
)

from .ai import integration_settings
from .api import EnvelopeMixin
from .models import PushDevice, PushReceipt


def public_config():
    config = integration_settings()
    return {
        "enabled": bool(
            config.push_enabled
            and config.firebase_project_id
            and config.firebase_vapid_key
        ),
        "projectId": config.firebase_project_id,
        "apiKey": config.firebase_api_key,
        "appId": config.firebase_app_id,
        "messagingSenderId": config.firebase_sender_id,
        "vapidKey": config.firebase_vapid_key,
    }


def request_json(url, payload, headers=None, form=False):
    data = urlencode(payload).encode() if form else json.dumps(payload).encode()
    request = Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded"
            if form
            else "application/json",
            **(headers or {}),
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read())
    except HTTPError:
        raise
    except (URLError, TimeoutError, ValueError) as error:
        raise NotificationDeliveryError("push_provider_unavailable") from error


def access_token(config):
    raw = os.getenv(config.firebase_service_account_env_var, "")
    key = (
        "fcm-oauth-"
        + hashlib.sha256((config.firebase_project_id + raw).encode()).hexdigest()
    )
    cached = cache.get(key)
    if cached:
        return cached
    try:
        account = json.loads(raw)
        if account["project_id"] != config.firebase_project_id:
            raise ValueError
        now = int(time.time())

        def encode(value):
            return base64.urlsafe_b64encode(
                json.dumps(value, separators=(",", ":")).encode()
            ).rstrip(b"=")

        body = (
            encode({"alg": "RS256", "typ": "JWT"})
            + b"."
            + encode(
                {
                    "iss": account["client_email"],
                    "scope": "https://www.googleapis.com/auth/firebase.messaging",
                    "aud": "https://oauth2.googleapis.com/token",
                    "iat": now,
                    "exp": now + 3600,
                }
            )
        )
        private_key = serialization.load_pem_private_key(
            account["private_key"].encode(), password=None
        )
        if not isinstance(private_key, RSAPrivateKey):
            raise ValueError("RSA service-account key required")
        signature = private_key.sign(body, padding.PKCS1v15(), hashes.SHA256())
        assertion = (
            body + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")
        ).decode()
        result = request_json(
            "https://oauth2.googleapis.com/token",
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            form=True,
        )
        token = result["access_token"]
        cache.set(key, token, min(int(result.get("expires_in", 3600)) - 60, 3300))
        return token
    except (KeyError, TypeError, ValueError, HTTPError) as error:
        raise NotificationDeliveryError("push_credentials_invalid") from error


def deliver_push(notification):
    config = integration_settings()
    if not config.push_enabled:
        raise NotificationDeliveryError("push_disabled")
    devices = list(PushDevice.objects.filter(user=notification.user, is_active=True))
    if not devices:
        raise NotificationDeliveryError("push_no_devices")
    token = access_token(config)
    failures = False
    for device in devices:
        with transaction.atomic():
            receipt, _ = PushReceipt.objects.get_or_create(
                notification=notification, device=device
            )
            receipt = PushReceipt.objects.select_for_update().get(pk=receipt.pk)
            if receipt.status in {"sent", "invalid"}:
                continue
            try:
                result = request_json(
                    f"https://fcm.googleapis.com/v1/projects/{config.firebase_project_id}/messages:send",
                    {
                        "message": {
                            "token": device.token,
                            "notification": {
                                "title": notification.subject,
                                "body": notification.body,
                            },
                            "data": {"notification_id": str(notification.id)},
                        }
                    },
                    {"Authorization": f"Bearer {token}"},
                )
                if not result.get("name"):
                    raise NotificationDeliveryError("push_invalid_response")
                receipt.status = "sent"
                receipt.provider_reference = result["name"][:255]
            except HTTPError as error:
                try:
                    details = (
                        json.loads(error.read()).get("error", {}).get("details", [])
                    )
                    invalid = any(
                        item.get("errorCode") == "UNREGISTERED" for item in details
                    )
                except (ValueError, AttributeError):
                    invalid = False
                if invalid:
                    PushDevice.objects.filter(pk=device.pk).update(is_active=False)
                    receipt.status = "invalid"
                else:
                    receipt.status = "failed"
                    failures = True
            except NotificationDeliveryError:
                receipt.status = "failed"
                failures = True
            receipt.save()
    if failures:
        raise NotificationDeliveryError("push_delivery_incomplete")
    if not PushReceipt.objects.filter(
        notification=notification, status="sent"
    ).exists():
        raise NotificationDeliveryError("push_no_valid_devices")
    return NotificationDeliveryResult(provider_reference=f"fcm-{notification.id}")


class PushConfigSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    projectId = serializers.CharField()
    apiKey = serializers.CharField()
    appId = serializers.CharField()
    messagingSenderId = serializers.CharField()
    vapidKey = serializers.CharField()


class PushConfigView(EnvelopeMixin, GenericAPIView):
    serializer_class = PushConfigSerializer
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request):
        return Response(public_config(), headers={"Cache-Control": "no-store"})


class DeviceSerializer(serializers.Serializer):
    token = serializers.CharField(min_length=20, max_length=4096, trim_whitespace=True)
    label = serializers.CharField(max_length=100, required=False, default="Browser")


class PushDeviceView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = DeviceSerializer

    def post(self, request):
        if not integration_settings().push_enabled:
            raise ValidationError("Push notifications are disabled.")
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        digest = hashlib.sha256(data["token"].encode()).hexdigest()
        with transaction.atomic():
            from apps.accounts.models import User

            User.objects.select_for_update().get(pk=request.user.pk)
            previous = PushDevice.objects.filter(token_digest=digest).first()
            if previous and previous.user_id != request.user.id and previous.is_active:
                raise ValidationError(
                    "Disable notifications for the previous account "
                    "on this browser first."
                )
            if (
                not previous
                and PushDevice.objects.filter(user=request.user, is_active=True).count()
                >= 20
            ):
                raise ValidationError(
                    "Remove an existing push device before adding another."
                )
            device, _ = PushDevice.objects.update_or_create(
                token_digest=digest,
                defaults={
                    "user": request.user,
                    "token": data["token"],
                    "label": data["label"],
                    "is_active": True,
                },
            )
        return Response({"id": device.id, "enabled": True})

    def delete(self, request):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        digest = hashlib.sha256(form.validated_data["token"].encode()).hexdigest()
        PushDevice.objects.filter(user=request.user, token_digest=digest).update(
            is_active=False
        )
        return Response(status=204)
