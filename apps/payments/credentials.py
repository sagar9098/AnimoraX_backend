"""Encrypted gateway credentials, with existing environment settings as fallback."""

import base64
import hashlib
import json
import os

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from .providers.base import PaymentProviderError

FIELDS = {
    "key_id": "key_id_env_var",
    "key_secret": "key_secret_env_var",
    "webhook_secret": "webhook_secret_env_var",
}
ID_REQUIRED = {
    "razorpay",
    "paypal",
    "phonepe",
    "sslcommerz",
    "liqpay",
    "paytabs",
    "paymob",
    "paytm",
    "senangpay",
}
SIGNED_CALLBACK = {"bkash", "sslcommerz", "liqpay", "paytabs", "paytm", "senangpay"}


def _cipher():
    key = hashlib.sha256(
        (settings.SECRET_KEY + ":payment-credentials:v1").encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_credentials(values):
    return _cipher().encrypt(json.dumps(values).encode())


def stored_credentials(provider):
    encrypted = getattr(provider, "encrypted_credentials", b"")
    if not encrypted:
        return {}
    try:
        values = json.loads(_cipher().decrypt(bytes(encrypted)))
        if not isinstance(values, dict):
            raise ValueError
        return values
    except (InvalidToken, ValueError, TypeError) as error:
        raise PaymentProviderError("credentials_unavailable") from error


def credential(provider, name, error_code="credentials_unavailable"):
    value = stored_credentials(provider).get(name) or os.getenv(
        getattr(provider, FIELDS[name], ""), ""
    )
    if not value:
        raise PaymentProviderError(error_code)
    return value


def required_credentials(adapter):
    result = ["key_secret"]
    if adapter in ID_REQUIRED:
        result.append("key_id")
    if adapter not in SIGNED_CALLBACK:
        result.append("webhook_secret")
    return result


def credential_status(provider):
    try:
        stored = stored_credentials(provider)
    except PaymentProviderError:
        return {
            "ready": False,
            "decryption_error": True,
            "fields": {name: "unavailable" for name in FIELDS},
        }
    fields = {
        name: "saved"
        if stored.get(name)
        else "environment"
        if os.getenv(getattr(provider, env_field, ""), "")
        else "missing"
        for name, env_field in FIELDS.items()
    }
    ready = all(
        fields[name] != "missing"
        for name in required_credentials(provider.adapter_code)
    )
    return {"ready": ready, "decryption_error": False, "fields": fields}
