"""Deployment checks for marketplace licence clients only."""

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.conf import settings
from django.core.checks import Error, Tags, register


@register(Tags.security, deploy=True)
def licensing_deployment_checks(app_configs, **kwargs):
    if settings.DEBUG:
        return []
    try:
        public_key = serialization.load_pem_public_key(
            settings.LICENSE_ED25519_PUBLIC_KEY.replace("\\n", "\n").encode()
        )
        if not isinstance(public_key, Ed25519PublicKey):
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        return [Error("A valid Ed25519 license public key is required.", id="licensing.E003")]
    return []
