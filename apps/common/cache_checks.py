import ipaddress
import math

from django.conf import settings
from django.core.checks import Error, Warning, register


@register()
def shared_cache_check(app_configs, **kwargs):
    errors = []
    if (
        not 1 <= settings.API_TOKEN_BUCKET_CAPACITY <= 10000
        or not math.isfinite(settings.API_TOKEN_BUCKET_REFILL_PER_SECOND)
        or not 0 < settings.API_TOKEN_BUCKET_REFILL_PER_SECOND <= 10000
    ):
        errors.append(
            Error(
                "Token bucket capacity/refill must be positive and bounded.",
                id="common.E004",
            )
        )
    for value in settings.API_TRUSTED_PROXY_CIDRS:
        try:
            ipaddress.ip_network(value)
        except ValueError:
            errors.append(
                Error(
                    "API_TRUSTED_PROXY_CIDRS contains an invalid network.",
                    id="common.E005",
                )
            )
    if settings.API_CACHE_ENABLED and not settings.DEBUG and not settings.REDIS_URL:
        errors.append(
            Warning(
                "REDIS_URL is not configured; API reads use "
                "process-local coordination and MySQL.",
                id="common.W001",
            )
        )
    if settings.API_CACHE_WAIT_SECONDS <= 0 or settings.API_CACHE_LOCK_SECONDS <= 0:
        errors.append(
            Error("API cache wait/lock intervals must be positive.", id="common.E002")
        )
    if (
        min(
            settings.REDIS_SOCKET_CONNECT_TIMEOUT,
            settings.REDIS_SOCKET_TIMEOUT,
            settings.REDIS_RETRY_SECONDS,
            settings.API_CACHE_FALLBACK_TTL,
        )
        <= 0
    ):
        errors.append(
            Error(
                "Redis timeouts, retry interval and fallback TTL must be positive.",
                id="common.E003",
            )
        )
    return errors
