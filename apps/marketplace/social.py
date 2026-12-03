import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request
from apps.common.outbound import urlopen

import jwt
from django.contrib.auth.models import Group
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.accounts.models import User
from apps.accounts.services.registration import create_token_pair
from apps.common import api_serializers as serializers

from .ai import integration_settings
from .api import EnvelopeMixin
from .models import OAuthState, SocialIdentity

google_keys = jwt.PyJWKClient(
    "https://www.googleapis.com/oauth2/v3/certs", cache_keys=True
)


def google_configuration():
    config = integration_settings()
    client = os.getenv(config.google_client_id_env_var, "")
    secret = os.getenv(config.google_client_secret_env_var, "")
    if (
        not config.google_login_enabled
        or not client
        or not secret
        or not config.google_redirect_uri
    ):
        raise ValidationError("Google sign-in is not configured.")
    return config, client, secret


def start_google_login():
    config, client, _ = google_configuration()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    nonce = secrets.token_urlsafe(32)
    OAuthState.objects.create(
        state_digest=hashlib.sha256(state.encode()).hexdigest(),
        verifier=verifier,
        nonce=nonce,
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": client,
            "redirect_uri": config.google_redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return {
        "state": state,
        "authorization_url": url,
        "redirect_uri": config.google_redirect_uri,
    }


def finish_google_login(*, code, state, browser_state):
    config, client, secret = google_configuration()
    if not hmac.compare_digest(state, browser_state):
        raise ValidationError("Sign-in state is invalid. Start sign-in again.")
    with transaction.atomic():
        pending = (
            OAuthState.objects.select_for_update()
            .filter(
                state_digest=hashlib.sha256(state.encode()).hexdigest(),
                provider="google",
                consumed_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .first()
        )
        if not pending:
            raise ValidationError("Sign-in has expired or was already used.")
        pending.consumed_at = timezone.now()
        pending.save(update_fields=("consumed_at", "updated_at"))
    request = Request(
        "https://oauth2.googleapis.com/token",
        data=urlencode(
            {
                "code": code,
                "client_id": client,
                "client_secret": secret,
                "redirect_uri": config.google_redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": pending.verifier,
            }
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=15) as response:
            tokens = json.load(response)
        key = google_keys.get_signing_key_from_jwt(tokens["id_token"]).key
        identity = jwt.decode(
            tokens["id_token"],
            key,
            algorithms=["RS256"],
            audience=client,
            issuer=["https://accounts.google.com", "accounts.google.com"],
            options={"require": ["exp", "iat", "sub", "aud", "iss", "nonce"]},
        )
        if (
            identity["nonce"] != pending.nonce
            or identity.get("email_verified") is not True
            or not identity.get("email")
        ):
            raise ValueError
    except (
        HTTPError,
        URLError,
        TimeoutError,
        ValueError,
        KeyError,
        jwt.PyJWTError,
        jwt.PyJWKClientError,
    ) as error:
        raise ValidationError(
            "Google could not verify this sign-in. Please start again."
        ) from error
    email = identity["email"].strip().casefold()
    with transaction.atomic():
        linked = (
            SocialIdentity.objects.select_related("user")
            .filter(provider="google", subject=identity["sub"])
            .first()
        )
        if linked:
            user = linked.user
        else:
            user = User.objects.filter(email__iexact=email).first()
            if user and (
                user.is_superuser
                or user.is_staff
                or user.groups.exclude(name="customer").exists()
            ):
                raise ValidationError(
                    "Sign in with your password to access this staff or seller account."
                )
            if user is None:
                user = User.objects.create_user(
                    email=email,
                    password=None,
                    first_name=str(identity.get("given_name", ""))[:150],
                    last_name=str(identity.get("family_name", ""))[:150],
                )
                user.groups.add(Group.objects.get(name="customer"))
            SocialIdentity.objects.get_or_create(
                provider="google", subject=identity["sub"], defaults={"user": user}
            )
        if (
            user.is_superuser
            or user.is_staff
            or user.groups.exclude(name="customer").exists()
        ):
            raise ValidationError(
                "Staff and seller accounts must use password sign-in."
            )
        if not user.is_active:
            raise ValidationError("This account is inactive.")
    return create_token_pair(user)


class GoogleStartView(EnvelopeMixin, GenericAPIView):
    serializer_class = serializers.Serializer
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def post(self, request):
        return Response(start_google_login(), headers={"Cache-Control": "no-store"})


class GoogleCallbackSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=4096)
    state = serializers.CharField(max_length=128)
    browser_state = serializers.CharField(max_length=128)


class GoogleCallbackView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = GoogleCallbackSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(
            {"tokens": finish_google_login(**serializer.validated_data)},
            headers={"Cache-Control": "no-store"},
        )
