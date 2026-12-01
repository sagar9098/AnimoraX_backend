from django.conf import settings
from django.core.checks import Error, register


@register()
def shared_cache_check(app_configs, **kwargs):
    errors = []
    if settings.API_CACHE_ENABLED and not settings.DEBUG and not settings.REDIS_URL:
        errors.append(
            Error("API caching requires REDIS_URL in production.", id="common.E001")
        )
    if settings.API_CACHE_WAIT_SECONDS <= 0 or settings.API_CACHE_LOCK_SECONDS <= 0:
        errors.append(
            Error("API cache wait/lock intervals must be positive.", id="common.E002")
        )
    return errors
