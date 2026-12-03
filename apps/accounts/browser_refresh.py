"""Bound browser refresh exchange: one JWT rotation across all API workers."""

import base64
import hashlib
import json
from datetime import timedelta

from cryptography.fernet import Fernet
from cryptography.fernet import InvalidToken as InvalidCiphertext
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.tokens import RefreshToken, UntypedToken
from rest_framework_simplejwt.utils import get_md5_hash_password

from apps.common import api_serializers as serializers

from .models import BrowserRefreshRotation, User


class BrowserRefreshInput(serializers.Serializer):
    refresh = serializers.CharField(max_length=8192)
    binding = serializers.RegexField(r"^[a-zA-Z0-9_-]{32,128}$", max_length=128)


def signed_refresh_user(value):
    try:
        token = UntypedToken(value)
        if token.get("token_type") != "refresh":
            raise TokenError("Refresh token required")
        return token, token["user_id"]
    except (TokenError, KeyError, TypeError, ValueError) as error:
        raise AuthenticationFailed(
            "The refresh session is invalid or expired."
        ) from error


def cipher():
    key = hashlib.sha256(
        (settings.SECRET_KEY + ":browser-refresh:v1").encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key))


@transaction.atomic
def rotate_browser_session(refresh, binding):
    token, user_id = signed_refresh_user(refresh)
    try:
        user = User.objects.select_for_update().get(
            pk=user_id, is_active=True, deleted_at__isnull=True
        )
    except (User.DoesNotExist, ValueError) as error:
        raise AuthenticationFailed("The refresh session is unavailable.") from error
    jti = str(token["jti"])
    if jwt_settings.CHECK_REVOKE_TOKEN and token.get(
        jwt_settings.REVOKE_TOKEN_CLAIM
    ) != get_md5_hash_password(user.password):
        raise AuthenticationFailed("The password has changed. Sign in again.")
    digest = hashlib.sha256(binding.encode()).hexdigest()
    now = timezone.now()
    prior = BrowserRefreshRotation.objects.filter(pk=jti).first()
    if prior:
        if prior.expires_at <= now or not constant_time_compare(
            prior.binding_hash, digest
        ):
            raise AuthenticationFailed("The refresh token was already used.")
        try:
            tokens = json.loads(cipher().decrypt(bytes(prior.encrypted_tokens)))
            # A logout/blacklist of the accepted child must invalidate cached
            # exchanges too. Never resurrect a revoked child session.
            child = RefreshToken(tokens["refresh"])
            if str(child["user_id"]) != str(user.pk):
                raise TokenError("Session mismatch")
            if jwt_settings.CHECK_REVOKE_TOKEN and child.get(
                jwt_settings.REVOKE_TOKEN_CLAIM
            ) != get_md5_hash_password(user.password):
                raise TokenError("Password changed")
        except (InvalidCiphertext, TokenError, KeyError, ValueError) as error:
            raise AuthenticationFailed("The refresh session is unavailable.") from error
        return tokens
    form = TokenRefreshSerializer(data={"refresh": refresh})
    form.is_valid(raise_exception=True)
    tokens = dict(form.validated_data)
    BrowserRefreshRotation.objects.create(
        jti=jti,
        user=user,
        binding_hash=digest,
        encrypted_tokens=cipher().encrypt(json.dumps(tokens).encode()),
        expires_at=now + timedelta(seconds=10),
    )
    BrowserRefreshRotation.objects.filter(expires_at__lt=now).exclude(pk=jti).delete()
    return tokens


class BrowserRefreshView(GenericAPIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = BrowserRefreshInput

    def post(self, request):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        try:
            tokens = rotate_browser_session(**form.validated_data)
        except TokenError as error:
            raise AuthenticationFailed(
                "The refresh session is invalid or expired."
            ) from error
        return Response({"status": "success", "data": {"tokens": tokens}})
