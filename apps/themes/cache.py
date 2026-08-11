import hashlib
import json

from django.conf import settings
from django.core.cache import cache


def _version_key(scope, target_id):
    target = target_id or "_"
    return f"themes:assignment-version:{scope}:{target}"


def assignment_cache_version(scope, target_id):
    key = _version_key(scope, target_id)
    value = cache.get(key)
    if value is None:
        value = 1
        cache.set(key, value, timeout=None)
    return value


def bump_assignment_cache(scope, target_id):
    key = _version_key(scope, target_id)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 2, timeout=None)


def resolution_cache_key(*, candidates, mode, low_end, reduced_motion):
    versions = [
        [scope, target, assignment_cache_version(scope, target)]
        for scope, target in candidates
    ]
    digest = hashlib.sha256(
        json.dumps(
            {
                "versions": versions,
                "mode": mode,
                "low_end": low_end,
                "reduced_motion": reduced_motion,
            },
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return f"themes:resolved:{digest}"


def cache_timeout(seconds_until_schedule=None):
    timeout = settings.THEME_CACHE_TIMEOUT
    if seconds_until_schedule is not None:
        timeout = min(timeout, max(1, int(seconds_until_schedule)))
    return timeout
