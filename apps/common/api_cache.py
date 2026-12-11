"""Cache-aside reads with one refresh leader and bounded waiting followers."""

import copy
import hashlib
import json
import random
import secrets
import threading
import time
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import RedisError
from rest_framework.exceptions import APIException
from rest_framework.response import Response

CACHE_ERRORS = (RedisError, ConnectionInterrupted)

# Policies are intentionally different; key-specific jitter spreads expiration.
POLICIES = {
    "category_tree": 601,
    "catalogue": 421,
    "category_schema": 313,
    "products_list": 31,
    "product_detail": 43,
    "product_filters": 173,
    "suggestions": 71,
    "recommendations": 53,
    "homepage": 61,
    "themes": 127,
    "content_list": 181,
    "content_detail": 193,
    "stores_list": 97,
    "store_detail": 107,
    "offers": 29,
    "seo": 83,
    "reports": 19,
    "branding": 241,
    "currencies": 211,
    "analytics_config": 227,
    "redirect_lookup": 137,
    "personal_recommendations": 47,
}
_local_locks = [threading.Lock() for _ in range(128)]
_MISSING = object()
RELEASE = (
    "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('d"
    "el',KEYS[1]) else return 0 end"
)
RENEW = (
    "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('p"
    "expire',KEYS[1],ARGV[2]) else return 0 end"
)
PUBLISH = (
    "if redis.call('get',KEYS[1]) == ARGV[1] then redis.call('set',KEY"
    "S[2],ARGV[2],'PX',ARGV[3]); redis.call('del',KEYS[1]); return 1 e"
    "lse return 0 end"
)


class CacheBusy(APIException):
    status_code = 503
    default_detail = "This data is being refreshed. Please retry shortly."
    default_code = "cache_refresh_pending"

    def __init__(self):
        super().__init__()
        self.wait = 1


class NotCacheable(Exception):
    def __init__(self, response):
        self.response = response


def ttl_for(policy, key):
    base = POLICIES[policy]
    next_base = min(
        (value for value in POLICIES.values() if value > base),
        default=base + base // 10 + 1,
    )
    spread = max(1, min(base // 10, next_base - base - 1))
    jitter = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) % spread
    return base + jitter


def scheduled_ttl(policy, maximum):
    """Expiry never crosses a publication/promotion/theme schedule boundary."""
    from django.db.models import Min
    from django.utils import timezone

    models = []
    if policy.startswith("content"):
        from apps.marketplace.models import ContentPage

        models.append((ContentPage, ("publish_at",)))
    elif policy == "homepage":
        from apps.storefront.models import HomepageSection

        models.append((HomepageSection, ("starts_at", "ends_at")))
    elif policy == "themes":
        from apps.themes.models import ThemeAssignment

        models.append((ThemeAssignment, ("starts_at", "ends_at")))
    elif policy == "offers":
        from apps.promotions.models import Promotion

        models.append((Promotion, ("starts_at", "ends_at")))
    now = timezone.now()
    for model, fields in models:
        for field in fields:
            next_change = model.objects.filter(**{field + "__gt": now}).aggregate(
                value=Min(field)
            )["value"]
            if next_change:
                maximum = min(maximum, max(0.001, (next_change - now).total_seconds()))
    return maximum


def generation(family):
    key = f"api-generation:{family}"
    value = cache.get(key)
    if value is None:
        candidate = secrets.token_hex(16)
        cache.add(key, candidate, timeout=None)
        value = cache.get(key)
        if value is None:
            raise CacheBusy()
    return value


def invalidate(family="public"):
    cache.set(f"api-generation:{family}", secrets.token_hex(16), timeout=None)


def _redis_client():
    if getattr(cache, "using_fallback", False):
        return None
    client = getattr(cache, "client", None)
    return (
        client.get_client(write=True)
        if client and hasattr(client, "get_client")
        else None
    )


def local_singleflight(key, loader, ttl, loaded=_MISSING):
    lock = _local_locks[
        int(hashlib.sha256(key.encode()).hexdigest(), 16) % len(_local_locks)
    ]
    # During an outage, queue local followers instead of returning a cache-only 503.
    with lock:
        hit = cache.get(key, _MISSING)
        if hit is not _MISSING:
            return hit, "FALLBACK" if getattr(
                cache, "using_fallback", False
            ) else "WAIT"
        value = loader() if loaded is _MISSING else loaded
        expiry = ttl(value) if callable(ttl) else ttl
        fallback = getattr(cache, "using_fallback", False)
        if fallback:
            expiry = min(expiry, settings.API_CACHE_FALLBACK_TTL)
            if isinstance(value, dict) and "ttl" in value:
                value["ttl"] = expiry
        cache.set(key, value, timeout=expiry)
        return value, "FALLBACK" if fallback else "MISS"


def singleflight(key, loader, ttl):
    """Never fall through to duplicate database work when followers time out."""
    wait = float(getattr(settings, "API_CACHE_WAIT_SECONDS", 3))
    lease = float(getattr(settings, "API_CACHE_LOCK_SECONDS", 30))
    loaded = _MISSING
    try:
        hit = cache.get(key, _MISSING)
        if hit is not _MISSING:
            return hit, "FALLBACK" if getattr(cache, "using_fallback", False) else "HIT"
        redis = _redis_client()
        if redis is None:
            return local_singleflight(key, loader, ttl)
        owner = secrets.token_hex(24)
        lock_key, data_key = cache.make_key(key + ":refresh"), cache.make_key(key)
        deadline = time.monotonic() + wait
        waited = False
        while True:
            if redis.set(lock_key, owner, nx=True, px=int(lease * 1000)):
                break
            waited = True
            hit = cache.get(key, _MISSING)
            if hit is not _MISSING:
                return hit, "WAIT"
            if time.monotonic() >= deadline:
                raise CacheBusy()
            time.sleep(random.uniform(0.025, 0.06))
        stop = threading.Event()

        def keep_lease():
            while not stop.wait(max(0.05, lease / 3)):
                try:
                    if not redis.eval(RENEW, 1, lock_key, owner, int(lease * 1000)):
                        return
                except Exception:
                    return

        renewal = threading.Thread(target=keep_lease, daemon=True)
        renewal.start()
        try:
            hit = cache.get(key, _MISSING)
            if hit is not _MISSING:
                return hit, "WAIT" if waited else "HIT"
            value = loader()
            loaded = value
            encoded = cache.client.encode(value)
            expiry = ttl(value) if callable(ttl) else ttl
            if not redis.eval(
                PUBLISH,
                2,
                lock_key,
                data_key,
                owner,
                encoded,
                max(1, int(expiry * 1000)),
            ):
                raise CacheBusy()
            return value, "MISS"
        finally:
            stop.set()
            renewal.join(timeout=0.1)
            try:
                redis.eval(RELEASE, 1, lock_key, owner)
            except CACHE_ERRORS:
                if hasattr(cache, "mark_unavailable"):
                    cache.mark_unavailable()
    except (CacheBusy, NotCacheable):
        raise
    except CACHE_ERRORS:
        if not settings.API_CACHE_DB_FALLBACK:
            raise CacheBusy() from None
        if hasattr(cache, "mark_unavailable"):
            cache.mark_unavailable()
        return local_singleflight(key, loader, ttl, loaded)


def response_cache(request, loader, policy, private=False):
    if request.method != "GET" or not getattr(settings, "API_CACHE_ENABLED", True):
        return loader()
    family = "reports" if policy == "reports" else "public"
    try:
        actor = (
            {
                "id": str(request.user.pk),
                "roles": sorted(request.user.groups.values_list("name", flat=True))
                if request.user.is_authenticated
                else [],
                "scopes": getattr(request.user, "admin_scopes", None),
                "staff": request.user.is_staff,
            }
            if private
            else None
        )
        material = json.dumps(
            {
                "path": request.path,
                "query": sorted(request.query_params.items()),
                "actor": actor,
                "language": request.headers.get("Accept-Language", "")[:200],
                "host": request.get_host(),
            },
            sort_keys=True,
            default=str,
        )
        digest = hashlib.sha256(material.encode()).hexdigest()
        key = f"api:{policy}:{generation(family)}:{digest}"
        ttl = ttl_for(policy, key)

        def build():
            response = loader()
            if not isinstance(response, Response) or response.status_code != 200:
                raise NotCacheable(response)
            return {
                "data": copy.deepcopy(response.data),
                "status": response.status_code,
                "headers": dict(response.items()),
                "ttl": scheduled_ttl(policy, ttl),
            }

        # Generation-scoped keys ensure administrative invalidation also drops
        # stale snapshots. Never retain prices, stock, schedules or private data.
        stale_safe = not private and policy in {
            "category_tree",
            "catalogue",
            "category_schema",
            "content_list",
            "content_detail",
            "branding",
            "currencies",
            "seo",
        }
        stale_key = key + ":stale"
        try:
            value, outcome = singleflight(key, build, lambda value: value["ttl"])
        except CacheBusy:
            value = cache.get(stale_key, _MISSING) if stale_safe else _MISSING
            if value is _MISSING:
                raise
            outcome = "STALE"
        if stale_safe and outcome != "STALE":
            cache.set(stale_key, value, timeout=value["ttl"] + 60)
        response = Response(
            copy.deepcopy(value["data"]),
            status=value["status"],
            headers=value["headers"],
        )
        response["X-API-Cache"] = outcome
        response["X-API-Cache-TTL"] = str(value["ttl"])
        response["Cache-Control"] = "private, no-store"
        return response
    except NotCacheable as result:
        return result.response
    except CacheBusy:
        raise
    except CACHE_ERRORS:
        if not settings.API_CACHE_DB_FALLBACK:
            raise CacheBusy() from None
        response = loader()
        response["X-API-Cache"] = "FALLBACK"
        response["X-API-Cache-TTL"] = "0"
        response["Cache-Control"] = "private, no-store"
        return response


def cached_read(**methods):
    """Wrap handlers, so DRF authentication/permissions always run before a hit."""

    def decorate(cls):
        for name, policy in methods.items():
            original = getattr(cls, name)

            def wrap(method, chosen):
                @wraps(method)
                def handler(self, request, *args, **kwargs):
                    return response_cache(
                        request,
                        lambda: method(self, request, *args, **kwargs),
                        chosen,
                        private=chosen
                        in {"reports", "homepage", "personal_recommendations"},
                    )

                return handler

            setattr(cls, name, wrap(original, policy))
        return cls

    return decorate
