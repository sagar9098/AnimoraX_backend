"""Keep public page reads from exhausting unrelated API request budgets."""

from hashlib import sha256

from rest_framework.throttling import AnonRateThrottle, UserRateThrottle


class EndpointAnonRateThrottle(AnonRateThrottle):
    def get_cache_key(self, request, view):
        key = super().get_cache_key(request, view)
        if key is None or request.method not in ("GET", "HEAD", "OPTIONS"):
            return key
        # Use the view/action, never the URL, query string or object ID: changing
        # filters and IDs must not let callers evade a resource's read limit.
        endpoint = (
            f"{type(view).__module__}.{type(view).__qualname__}:"
            f"{getattr(view, 'action', None) or 'read'}"
        )
        scope = sha256(endpoint.encode()).hexdigest()[:20]
        return f"{key}:read:{scope}"


class EndpointUserRateThrottle(UserRateThrottle):
    """Guests use only the anonymous throttle; authenticated reads are isolated."""

    def get_cache_key(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return None
        key = super().get_cache_key(request, view)
        if key is None or request.method not in ("GET", "HEAD", "OPTIONS"):
            return key
        endpoint = (
            f"{type(view).__module__}.{type(view).__qualname__}:"
            f"{getattr(view, 'action', None) or 'read'}"
        )
        scope = sha256(endpoint.encode()).hexdigest()[:20]
        return f"{key}:read:{scope}"
