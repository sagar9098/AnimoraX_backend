import uuid

from django.core.cache import cache

HOMEPAGE_CACHE_VERSION_KEY = "storefront:homepage:version"


def homepage_cache_version():
    return cache.get_or_set(HOMEPAGE_CACHE_VERSION_KEY, uuid.uuid4().hex, timeout=None)


def invalidate_homepage_cache():
    cache.set(HOMEPAGE_CACHE_VERSION_KEY, uuid.uuid4().hex, timeout=None)
