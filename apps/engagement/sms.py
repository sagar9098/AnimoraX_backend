"""SMS transport configured by unrestricted administrators."""

import base64
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from cryptography.fernet import InvalidToken
from django.conf import settings

from apps.common.outbound import urlopen

from .delivery import NotificationDeliveryError, NotificationDeliveryResult
from .models import SmsSettings
from .whatsapp import token_cipher


def sms_config():
    row = SmsSettings.objects.filter(pk=1).first()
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


def twilio_request(row, token, payload=None):
    credentials = base64.b64encode(f"{row.account_sid}:{token}".encode()).decode()
    path = "Messages.json" if payload is not None else ".json"
    url = f"https://api.twilio.com/2010-04-01/Accounts/{row.account_sid}"
    url += f"/{path}" if payload is not None else path
    request = Request(
        url,
        data=urlencode(payload).encode() if payload is not None else None,
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urlopen(
            request, timeout=settings.NOTIFICATION_DELIVERY_TIMEOUT_SECONDS
        ) as response:
            raw = response.read(65537)
        if len(raw) > 65536:
            raise NotificationDeliveryError("invalid_response")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except HTTPError as error:
        raise NotificationDeliveryError(f"http_{error.code}") from None
    except (URLError, OSError):
        raise NotificationDeliveryError("network_error") from None
    except ValueError:
        raise NotificationDeliveryError("invalid_response") from None


def deliver_sms(notification, *, transport):
    stored = sms_config()
    if stored is None:
        return None
    row, token = stored
    if not row.enabled:
        raise NotificationDeliveryError("sms_disabled_by_admin")
    if not token:
        raise NotificationDeliveryError("missing_credentials")
    phone = re.sub(r"[\s().-]", "", notification.user.mobile_number or "")
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
        raise NotificationDeliveryError("invalid_recipient_phone")
    body = notification.body
    if not body.strip() or len(body) > 1600:
        raise NotificationDeliveryError("invalid_sms_body")
    if row.provider == "twilio":
        payload = {"To": phone, "Body": body}
        if row.messaging_service_sid:
            payload["MessagingServiceSid"] = row.messaging_service_sid
        else:
            payload["From"] = row.sender
        result = twilio_request(row, token, payload)
        reference = result.get("sid")
        if result.get("error_code") or result.get("status") in (
            "failed",
            "undelivered",
            "canceled",
        ):
            raise NotificationDeliveryError("provider_rejected")
    else:
        result = transport(
            row.endpoint,
            {
                "recipient": phone,
                "subject": notification.subject,
                "body": body,
                "context": notification.context,
            },
            {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            settings.NOTIFICATION_DELIVERY_TIMEOUT_SECONDS,
        )
        reference = result.get("message_id") if isinstance(result, dict) else None
    if not isinstance(reference, str) or not reference or len(reference) > 128:
        raise NotificationDeliveryError("provider_rejected")
    return NotificationDeliveryResult(reference)
