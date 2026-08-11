from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from django.conf import settings
from django.core.checks import Error, Tags, register


@register(Tags.security, deploy=True)
def licensing_deployment_checks(app_configs, **kwargs):
    if settings.DEBUG:
        return []
    errors = []
    if settings.LICENSE_SERVER_ROLE not in {"customer", "author"}:
        errors.append(
            Error(
                "LICENSE_SERVER_ROLE must be customer or author.",
                id="licensing.E000",
            )
        )
    try:
        public_key = serialization.load_pem_public_key(
            settings.LICENSE_ED25519_PUBLIC_KEY.replace("\\n", "\n").encode()
        )
        if not isinstance(public_key, Ed25519PublicKey):
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        errors.append(
            Error(
                "A valid Ed25519 license public key is required.",
                id="licensing.E003",
            )
        )
    if settings.LICENSE_SERVER_ROLE == "author":
        try:
            Fernet(settings.LICENSE_PURCHASE_ENCRYPTION_KEY.encode())
        except (AttributeError, TypeError, ValueError):
            errors.append(
                Error(
                    "A valid Fernet purchase-code encryption key is required.",
                    id="licensing.E001",
                )
            )
        try:
            private_key = serialization.load_pem_private_key(
                settings.LICENSE_ED25519_PRIVATE_KEY.replace("\\n", "\n").encode(),
                password=None,
            )
            if not isinstance(private_key, Ed25519PrivateKey):
                raise ValueError
        except (AttributeError, TypeError, ValueError):
            errors.append(
                Error(
                    "A valid Ed25519 license private key is required.",
                    id="licensing.E002",
                )
            )
        if (
            settings.LICENSE_VERIFIER_MODE == "envato"
            and not settings.ENVATO_AUTHOR_TOKEN
        ):
            errors.append(
                Error(
                    "ENVATO_AUTHOR_TOKEN is required for Envato verification.",
                    id="licensing.E004",
                )
            )
    return errors
