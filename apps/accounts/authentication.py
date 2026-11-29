from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme
from rest_framework.exceptions import PermissionDenied
from rest_framework_simplejwt.authentication import JWTAuthentication

from .admin_scopes import delegated_request_allowed


class ScopedJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        authenticated = super().authenticate(request)
        if authenticated is None:
            return None
        user, token = authenticated
        if (
            not user.is_superuser
            and user.admin_scopes is not None
            and not delegated_request_allowed(request, user.admin_scopes)
        ):
            raise PermissionDenied(
                "This administrator does not have access to this area."
            )
        return user, token


class ScopedJWTScheme(SimpleJWTScheme):
    target_class = ScopedJWTAuthentication
