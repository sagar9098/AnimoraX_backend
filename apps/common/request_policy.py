"""HTTP demo policy and shared, atomic per-identity token buckets."""

import hashlib
import ipaddress
import logging
import math
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.http import JsonResponse
from django.utils import timezone
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
EXPORT_FORMATS = frozenset(
    {"csv", "xlsx", "xls", "pdf", "sql", "dump", "zip", "backup"}
)
BLOCKED_SEGMENTS = frozenset(
    {
        "export",
        "exports",
        "backup",
        "backups",
        "restore",
        "restore-database",
        "backup-database",
    }
)
_local = {}
_local_lock = threading.Lock()
logger = logging.getLogger("security.rate_limit")

TOKEN_BUCKET = """
local now_parts = redis.call('TIME')
local now = tonumber(now_parts[1]) + tonumber(now_parts[2]) / 1000000
local capacity, refill = tonumber(ARGV[1]), tonumber(ARGV[2])
local previous = redis.call('HMGET', KEYS[1], 'tokens', 'updated')
local tokens = tonumber(previous[1]) or capacity
local updated = tonumber(previous[2]) or now
now = math.max(now, updated)
tokens = math.min(capacity, tokens + (now - updated) * refill)
local allowed, retry = 0, 0
if tokens >= 1 then
  allowed = 1
  tokens = tokens - 1
else
  retry = math.ceil((1 - tokens) / refill)
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'updated', now)
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / refill) + 60)
return {allowed, math.floor(tokens), retry}
"""


def policy_error(code, message, status):
    response = JsonResponse(
        {"status": "error", "error": {"code": code, "details": message}}, status=status
    )
    response["Cache-Control"] = "private, no-store"
    return response


def demo_request_blocked(request):
    if demo_session_request(request):
        return False
    if request.method not in SAFE_METHODS:
        return True
    parts = request.path.strip("/").lower().split("/")
    segments = {value.split(".", 1)[0] for value in parts}
    if segments & BLOCKED_SEGMENTS:
        return True
    if any(
        value.rsplit(".", 1)[-1] in EXPORT_FORMATS for value in parts if "." in value
    ):
        return True
    return any(
        value.strip().lower() in EXPORT_FORMATS
        for key in ("output", "format", "export")
        for value in request.GET.getlist(key)
    )


def demo_session_request(request):
    return request.method == "POST" and request.path.rstrip("/") in {
        "/api/v1/auth/login",
        "/api/v1/auth/token",
        "/api/v1/auth/token/refresh",
        "/api/v1/auth/browser-refresh",
        "/api/v1/auth/logout",
    }


def _deny_demo_writes(execute, sql, params, many, context):
    # ORM reads may lazily create singleton settings. Reject those writes too,
    # including GET handlers, and prevent SELECT ... INTO OUTFILE exports.
    normalized = " ".join(sql.upper().split())
    if (
        normalized not in {"BEGIN", "COMMIT", "ROLLBACK"}
        and not normalized.startswith(
            (
                "SELECT ",
                "SHOW ",
                "DESCRIBE ",
                "EXPLAIN ",
                "SET ",
                "START TRANSACTION",
                "SAVEPOINT ",
                "RELEASE SAVEPOINT ",
                "ROLLBACK TO SAVEPOINT ",
            )
        )
        or " INTO OUTFILE " in normalized
        or " INTO DUMPFILE " in normalized
    ):
        raise PermissionDenied(
            "This demo is read-only. Data changes and exports are disabled."
        )
    return execute(sql, params, many, context)


class ReadOnlyDemoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.READ_ONLY_DEMO:
            return self.get_response(request)
        # First-run ownership is checked by the setup-key permission and permanent
        # database receipt. This exact bootstrap surface must work before login,
        # including when the host enabled demo mode before its first installation.
        if (request.method, request.path.rstrip("/")) in {
            ("GET", "/api/v1/install/status"),
            ("GET", "/api/v1/install/configuration"),
            ("POST", "/api/v1/install/complete"),
        }:
            return self.get_response(request)
        if demo_request_blocked(request):
            return policy_error(
                "read_only_demo",
                "This demo is read-only. Data changes and exports are disabled.",
                403,
            )
        if demo_session_request(request):
            # These exact routes only create/revoke sessions for existing accounts.
            # Refresh rotation/blacklisting must retain their security bookkeeping.
            response = self.get_response(request)
        else:
            with connection.execute_wrapper(_deny_demo_writes):
                response = self.get_response(request)
        if getattr(response, "streaming", False) and not getattr(
            response, "is_async", False
        ):
            original = response.streaming_content

            def guarded_stream():
                with connection.execute_wrapper(_deny_demo_writes):
                    yield from original

            response.streaming_content = guarded_stream()
        response["X-Read-Only-Demo"] = "true"
        return response


def client_identity(request):
    header = request.META.get("HTTP_AUTHORIZATION", "")
    if header.startswith("Bearer ") and len(header) <= 8192:
        try:
            token = JWTAuthentication().get_validated_token(header[7:].encode())
            return "user:" + str(
                token[settings.SIMPLE_JWT.get("USER_ID_CLAIM", "user_id")]
            )
        except (InvalidToken, TokenError, KeyError, ValueError, TypeError):
            pass
    # Trust forwarded IPs only through explicitly configured proxy networks.
    address = request.META.get("REMOTE_ADDR", "unknown")
    try:
        networks = [
            ipaddress.ip_network(value) for value in settings.API_TRUSTED_PROXY_CIDRS
        ]
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        chain = [value.strip() for value in forwarded.split(",") if value.strip()] + [
            address
        ]
        while len(chain) > 1 and any(
            ipaddress.ip_address(chain[-1]) in network for network in networks
        ):
            chain.pop()
        address = str(ipaddress.ip_address(chain[-1]))
    except ValueError:
        pass
    return "ip:" + address


def bucket_identity(request):
    identity = client_identity(request)
    if request.method in ("GET", "HEAD"):
        from django.urls import Resolver404, resolve

        try:
            match = resolve(request.path)
            # Route templates contain converters, not product IDs or filters.
            identity += ":read:" + match.route
        except Resolver404:
            pass
    return identity


def consume_local(key, capacity, refill):
    now = time.monotonic()
    with _local_lock:
        # Bound local development fallback memory; expired identities are purged.
        if len(_local) >= 10000:
            for previous, (_, updated) in list(_local.items()):
                if now - updated >= capacity / refill + 60:
                    _local.pop(previous, None)
            if len(_local) >= 10000 and key not in _local:
                return False, 0, 1
        tokens, updated = _local.get(key, (float(capacity), now))
        tokens = min(capacity, tokens + max(0, now - updated) * refill)
        allowed = tokens >= 1
        if allowed:
            tokens -= 1
        _local[key] = (tokens, now)
        return allowed, int(tokens), 0 if allowed else math.ceil((1 - tokens) / refill)


def consume_database(key, capacity, refill):
    """Preserve cross-worker enforcement and API availability on Redis outage."""
    from .models import ApiRateBucket

    digest = hashlib.sha256(key.encode()).hexdigest()
    with transaction.atomic():
        now = timezone.now()
        _, created = ApiRateBucket.objects.get_or_create(
            key=digest, defaults={"tokens": float(capacity), "updated_at": now}
        )
        bucket = ApiRateBucket.objects.select_for_update().get(pk=digest)
        now = max(timezone.now(), bucket.updated_at)
        tokens = min(
            capacity, bucket.tokens + (now - bucket.updated_at).total_seconds() * refill
        )
        allowed = tokens >= 1
        bucket.tokens = max(0, tokens - 1) if allowed else tokens
        bucket.updated_at = now
        bucket.save(update_fields=("tokens", "updated_at"))
        if created:
            ApiRateBucket.objects.filter(
                updated_at__lt=now - timedelta(seconds=capacity / refill + 60)
            ).exclude(pk=digest).delete()
        return (
            allowed,
            int(bucket.tokens),
            0 if allowed else math.ceil((1 - tokens) / refill),
        )


class TokenBucketMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            not settings.API_TOKEN_BUCKET_ENABLED
            or not request.path.startswith("/api/v1/")
            or request.path in {"/api/v1/health/", "/api/v1/health/ready/"}
            or request.method == "OPTIONS"
            or (
                request.method in ("GET", "HEAD")
                and request.path
                in {
                    "/api/v1/storefront/branding/logo/",
                    "/api/v1/storefront/branding/favicon/",
                }
            )
        ):
            return self.get_response(request)
        from .media import public_image_download_asset

        if public_image_download_asset(request) is not None:
            return self.get_response(request)
        capacity, refill = (
            settings.API_TOKEN_BUCKET_CAPACITY,
            settings.API_TOKEN_BUCKET_REFILL_PER_SECOND,
        )
        key = cache.make_key(
            "token-bucket:"
            + hashlib.sha256(bucket_identity(request).encode()).hexdigest()
        )
        mode = "redis"
        try:
            if not settings.REDIS_URL:
                raise ConnectionError("Shared Redis is not configured")
            client = cache.client.get_client(write=True)
            allowed, remaining, retry = client.eval(
                TOKEN_BUCKET, 1, key, capacity, refill
            )
        except Exception as error:
            try:
                if settings.READ_ONLY_DEMO:
                    raise ConnectionError("Demo mode forbids fallback database writes")
                allowed, remaining, retry = consume_database(key, capacity, refill)
                mode = (
                    "postgresql-fallback"
                    if connection.vendor == "postgresql"
                    else "mysql-fallback"
                )
            except Exception as fallback_error:
                if settings.DEBUG and not settings.READ_ONLY_DEMO:
                    mode = "local-development"
                    allowed, remaining, retry = consume_local(key, capacity, refill)
                else:
                    logger.warning(
                        "Shared rate limiter unavailable "
                        "(redis=%s, database=%s, read_only_demo=%s).",
                        type(error).__name__,
                        type(fallback_error).__name__,
                        settings.READ_ONLY_DEMO,
                    )
                    response = policy_error(
                        "rate_limit_unavailable",
                        "Request protection is temporarily unavailable. "
                        "Please retry shortly.",
                        503,
                    )
                    response["Retry-After"] = "1"
                    return response
        if allowed:
            response = self.get_response(request)
        else:
            response = policy_error(
                "rate_limited",
                "Too many requests. Wait for your request budget to refill.",
                429,
            )
            response["Retry-After"] = str(max(1, retry))
        response["X-RateLimit-Limit"] = str(capacity)
        response["X-RateLimit-Remaining"] = str(remaining)
        response["X-RateLimit-Refill-Per-Second"] = str(refill)
        response["X-RateLimit-Storage"] = mode
        return response
