import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request
from apps.common.outbound import urlopen

import jwt
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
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
from .social import GoogleCallbackSerializer

apple_keys = jwt.PyJWKClient("https://appleid.apple.com/auth/keys", cache_keys=True)


def configured(provider):
    config = integration_settings()
    if provider not in {"facebook", "apple"} or not getattr(
        config, f"{provider}_login_enabled"
    ):
        raise ValidationError("This sign-in provider is disabled.")
    client = os.getenv(getattr(config, f"{provider}_client_id_env_var"), "")
    redirect = getattr(config, f"{provider}_redirect_uri")
    if not client or not redirect:
        raise ValidationError("Sign-in is not configured.")
    return config, client, redirect


def remote_json(url, data=None, headers=None):
    request = Request(
        url,
        data=urlencode(data).encode() if data is not None else None,
        headers=headers or {},
        method="POST" if data is not None else "GET",
    )
    try:
        with urlopen(request, timeout=15) as response:
            result = json.load(response)
        if not isinstance(result, dict) or result.get("error"):
            raise ValueError
        return result
    except (HTTPError, URLError, TimeoutError, ValueError) as error:
        raise ValidationError(
            "The identity provider could not verify this sign-in."
        ) from error


def start_login(provider):
    _, client, redirect = configured(provider)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    OAuthState.objects.create(
        provider=provider,
        state_digest=hashlib.sha256(state.encode()).hexdigest(),
        verifier="",
        nonce=nonce,
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    params = {
        "client_id": client,
        "redirect_uri": redirect,
        "state": state,
        "response_type": "code",
    }
    if provider == "apple":
        params.update(scope="name email", nonce=nonce, response_mode="form_post")
        endpoint = "https://appleid.apple.com/auth/authorize"
    else:
        params.update(scope="email,public_profile")
        endpoint = "https://www.facebook.com/dialog/oauth"
    return {
        "state": state,
        "authorization_url": endpoint + "?" + urlencode(params),
        "redirect_uri": redirect,
    }


def consume_state(provider, state, browser_state):
    if not state or not hmac.compare_digest(state, browser_state):
        raise ValidationError("Sign-in state is invalid.")
    with transaction.atomic():
        pending = (
            OAuthState.objects.select_for_update()
            .filter(
                provider=provider,
                state_digest=hashlib.sha256(state.encode()).hexdigest(),
                consumed_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .first()
        )
        if not pending:
            raise ValidationError("Sign-in expired or was already used.")
        pending.consumed_at = timezone.now()
        pending.save(update_fields=("consumed_at", "updated_at"))
    return pending


def identity_tokens(provider, identity, *, link_verified_email):
    email = str(identity.get("email", "")).strip().casefold()
    subject = str(identity.get("sub", ""))
    if not subject or len(subject) > 255:
        raise ValidationError("The identity provider did not return a valid account.")
    try:
        with transaction.atomic():
            linked = (
                SocialIdentity.objects.select_related("user")
                .filter(provider=provider, subject=subject)
                .first()
            )
            user = linked.user if linked else None
            if not user:
                if not email:
                    raise ValidationError(
                        "Allow email access, or sign in using your password."
                    )
                serializers.EmailField().run_validation(email)
                user = User.objects.filter(email__iexact=email).first()
                if user and not link_verified_email:
                    raise ValidationError(
                        "An account already uses this email. Use password sign-in."
                    )
                if not user:
                    user = User.objects.create_user(
                        email=email,
                        password=None,
                        first_name=str(identity.get("given_name", ""))[:150],
                        last_name=str(identity.get("family_name", ""))[:150],
                    )
                    user.groups.add(Group.objects.get(name="customer"))
                SocialIdentity.objects.create(
                    provider=provider, subject=subject, user=user
                )
            if (
                not user.is_active
                or user.is_staff
                or user.is_superuser
                or user.groups.exclude(name="customer").exists()
            ):
                raise ValidationError("Use password sign-in for this account.")
    except IntegrityError as error:
        raise ValidationError(
            "This account changed during sign-in. Please retry."
        ) from error
    return create_token_pair(user)


def finish_login(provider, *, code, state, browser_state):
    config, client, redirect = configured(provider)
    pending = consume_state(provider, state, browser_state)
    if provider == "facebook":
        secret = os.getenv(config.facebook_client_secret_env_var, "")
        if not secret:
            raise ValidationError("Sign-in credentials are unavailable.")
        token = remote_json(
            "https://graph.facebook.com/oauth/access_token",
            {
                "client_id": client,
                "client_secret": secret,
                "redirect_uri": redirect,
                "code": code,
            },
        ).get("access_token")
        if not token:
            raise ValidationError("Sign-in could not be verified.")
        debug = remote_json(
            "https://graph.facebook.com/debug_token?"
            + urlencode({"input_token": token}),
            headers={"Authorization": f"Bearer {client}|{secret}"},
        ).get("data", {})
        if (
            debug.get("is_valid") is not True
            or str(debug.get("app_id")) != client
            or int(debug.get("expires_at", 0)) <= time.time()
        ):
            raise ValidationError("Sign-in token is invalid.")
        profile = remote_json(
            "https://graph.facebook.com/me?"
            + urlencode(
                {
                    "fields": "id,email,first_name,last_name",
                    "appsecret_proof": hmac.new(
                        secret.encode(), token.encode(), hashlib.sha256
                    ).hexdigest(),
                }
            ),
            headers={"Authorization": f"Bearer {token}"},
        )
        if profile.get("id") != debug.get("user_id"):
            raise ValidationError("Sign-in identity does not match.")
        return identity_tokens(
            provider,
            {
                "sub": profile["id"],
                "email": profile.get("email"),
                "given_name": profile.get("first_name"),
                "family_name": profile.get("last_name"),
            },
            link_verified_email=False,
        )
    now = int(time.time())
    try:
        team = os.environ[config.apple_team_id_env_var]
        key_id = os.environ[config.apple_key_id_env_var]
        key = os.environ[config.apple_private_key_env_var]
        secret = jwt.encode(
            {
                "iss": team,
                "iat": now,
                "exp": now + 300,
                "aud": "https://appleid.apple.com",
                "sub": client,
            },
            key,
            algorithm="ES256",
            headers={"kid": key_id},
        )
        tokens = remote_json(
            "https://appleid.apple.com/auth/token",
            {
                "client_id": client,
                "client_secret": secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect,
            },
        )
        identity = jwt.decode(
            tokens["id_token"],
            apple_keys.get_signing_key_from_jwt(tokens["id_token"]).key,
            algorithms=["RS256"],
            audience=client,
            issuer="https://appleid.apple.com",
            options={"require": ["exp", "iat", "sub", "aud", "iss", "nonce"]},
        )
        if (
            identity["nonce"] != pending.nonce
            or str(identity.get("email_verified")).lower() != "true"
        ):
            raise ValueError
    except (KeyError, ValueError, jwt.PyJWTError, jwt.PyJWKClientError) as error:
        raise ValidationError("Apple could not verify this sign-in.") from error
    return identity_tokens(provider, identity, link_verified_email=True)


class SocialStartView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = serializers.Serializer

    def post(self, request, provider):
        return Response(start_login(provider), headers={"Cache-Control": "no-store"})


class SocialCallbackView(EnvelopeMixin, GenericAPIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = GoogleCallbackSerializer

    def post(self, request, provider):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        return Response(
            {"tokens": finish_login(provider, **form.validated_data)},
            headers={"Cache-Control": "no-store"},
        )
