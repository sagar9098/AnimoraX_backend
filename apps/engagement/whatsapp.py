"""Meta Cloud API template delivery; credentials never enter campaign records."""

import base64
import hashlib
import json
import os
import re

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from .delivery import NotificationDeliveryError, NotificationDeliveryResult
from .preferences import template_category


def token_cipher():
    key = hashlib.sha256(("whatsapp-token:" + settings.SECRET_KEY).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def provider_config():
    from .models import WhatsAppSettings

    row = WhatsAppSettings.objects.filter(pk=1).first()
    if row is None:
        return None
    try:
        token = (
            token_cipher().decrypt(bytes(row.encrypted_token)).decode()
            if row.encrypted_token
            else ""
        )
    except InvalidToken:
        raise NotificationDeliveryError("credentials_unreadable") from None
    return row, token


def deliver_whatsapp(notification, *, transport):
    phone_id = settings.WHATSAPP_PHONE_NUMBER_ID
    version = settings.WHATSAPP_GRAPH_VERSION
    token = os.getenv(settings.NOTIFICATION_WHATSAPP_TOKEN_ENV_VAR, "")
    stored = provider_config()
    mapping = None
    if stored:
        row, token = stored
        if not row.enabled:
            raise NotificationDeliveryError("whatsapp_disabled_by_admin")
        phone_id, version, mapping = (
            row.phone_number_id,
            row.graph_version,
            row.templates,
        )
    if not phone_id or not token:
        raise NotificationDeliveryError("missing_credentials")
    if not re.fullmatch(r"[0-9]+", phone_id) or not re.fullmatch(
        r"v[0-9]+\.0", version
    ):
        raise NotificationDeliveryError("invalid_provider_config")
    phone = re.sub(r"[\s()+.-]", "", notification.user.mobile_number or "")
    if not re.fullmatch(r"[1-9][0-9]{7,14}", phone):
        raise NotificationDeliveryError("invalid_recipient_phone")
    try:
        if mapping is None:
            mapping = json.loads(settings.WHATSAPP_TEMPLATES_JSON)
        config = mapping.get(
            template_category(notification.template), mapping.get("default")
        )
        if not isinstance(config, dict):
            raise ValueError
        name = config["name"]
        language = config.get("language", "en_US")
        fields = config.get("body_fields", ["subject", "body"])
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-z0-9_]{1,512}", name)
            or not isinstance(language, str)
            or not re.fullmatch(r"[a-z]{2,3}(?:_[A-Z]{2})?", language)
            or not isinstance(fields, list)
            or len(fields) > 20
            or any(field not in ("subject", "body") for field in fields)
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise NotificationDeliveryError("invalid_whatsapp_template_config") from None
    parameters = [
        {"type": "text", "text": getattr(notification, field)} for field in fields
    ]
    if any(not item["text"].strip() or len(item["text"]) > 1024 for item in parameters):
        raise NotificationDeliveryError("invalid_template_parameters")
    template = {"name": name, "language": {"code": language}}
    if parameters:
        template["components"] = [{"type": "body", "parameters": parameters}]
    result = transport(
        f"https://graph.facebook.com/{version}/{phone_id}/messages",
        {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": phone,
            "type": "template",
            "template": template,
        },
        {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        settings.NOTIFICATION_DELIVERY_TIMEOUT_SECONDS,
    )
    try:
        reference = result["messages"][0]["id"]
        if (
            not isinstance(reference, str)
            or not reference
            or len(reference) > 128
            or result.get("error")
        ):
            raise ValueError
    except (ValueError, KeyError, IndexError, TypeError):
        raise NotificationDeliveryError("provider_rejected") from None
    return NotificationDeliveryResult(provider_reference=reference)
