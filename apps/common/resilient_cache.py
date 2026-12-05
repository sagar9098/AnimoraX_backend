"""Redis outage circuit; local coordination keeps MySQL reads available."""

import hashlib
import logging
import secrets
import threading
import time

from django.conf import settings
from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.locmem import LocMemCache
from django_redis.cache import RedisCache
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import RedisError

TRANSPORT_ERRORS = (RedisError, ConnectionInterrupted, OSError)
_states = {}
_guard = threading.Lock()


class ResilientRedisCache(RedisCache):
    def __init__(self, server, params):
        super().__init__(server, params)
        identity = hashlib.sha256((str(server) + self.key_prefix).encode()).hexdigest()
        self._fallback = LocMemCache("redis-fallback-" + identity, params)
        with _guard:
            self._state = _states.setdefault(
                identity,
                {"unavailable": False, "retry_at": 0, "probing": False, "dirty": set()},
            )

    @property
    def using_fallback(self):
        return self._state["unavailable"]

    def mark_unavailable(self):
        with _guard:
            first = not self._state["unavailable"]
            self._state.update(
                unavailable=True,
                probing=False,
                retry_at=time.monotonic() + settings.REDIS_RETRY_SECONDS,
            )
        if first:
            logging.getLogger("cache.redis").warning(
                "Redis unavailable; local coordination and database reads enabled."
            )

    def _local(self, method, *args, **kwargs):
        with _guard:
            if self._state["unavailable"]:
                if method in {"set", "add", "incr", "decr", "delete", "touch"} and args:
                    self._state["dirty"].add(args[0])
                elif method in {"set_many", "delete_many"} and args:
                    self._state["dirty"].update(args[0])
                return getattr(self._fallback, method)(*args, **kwargs)
        return self._dispatch(method, *args, **kwargs)

    def _dispatch(self, method, *args, **kwargs):
        with _guard:
            recovering = self._state["unavailable"]
            local = recovering and (
                time.monotonic() < self._state["retry_at"] or self._state["probing"]
            )
            if recovering and not local:
                self._state["probing"] = True
        if local:
            return self._local(method, *args, **kwargs)
        try:
            operation = getattr(super(), method)
            result = operation(*args, **kwargs)
            if recovering:
                # Serialize with local invalidations; preserve unrelated data.
                with _guard:
                    super().set(
                        "api-generation:public", secrets.token_hex(16), timeout=None
                    )
                    super().set(
                        "api-generation:reports", secrets.token_hex(16), timeout=None
                    )
                    super().set(
                        "storefront:homepage:version",
                        secrets.token_hex(16),
                        timeout=None,
                    )
                    super().delete("catalogue:active-category-tree:v1")
                    for key in tuple(self._state["dirty"]):
                        if str(key).startswith("themes:assignment-version:"):
                            super().set(key, time.time_ns(), timeout=None)
                    self._state.update(unavailable=False, probing=False, retry_at=0)
                    self._state["dirty"].clear()
                logging.getLogger("cache.redis").info(
                    "Redis recovered; cache generations refreshed."
                )
                if method in {"get", "get_many", "has_key"}:
                    result = operation(*args, **kwargs)
            return result
        except TRANSPORT_ERRORS:
            if not settings.API_CACHE_DB_FALLBACK:
                raise
            self.mark_unavailable()
            return self._local(method, *args, **kwargs)
        except Exception:
            if recovering:
                with _guard:
                    self._state["probing"] = False
            raise

    def get(self, key, default=None, version=None):
        return self._dispatch("get", key, default=default, version=version)

    def set(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        return self._dispatch("set", key, value, timeout=timeout, version=version)

    def add(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        return self._dispatch("add", key, value, timeout=timeout, version=version)

    def delete(self, key, version=None):
        return self._dispatch("delete", key, version=version)

    def get_many(self, keys, version=None):
        return self._dispatch("get_many", keys, version=version)

    def set_many(self, data, timeout=DEFAULT_TIMEOUT, version=None):
        return self._dispatch("set_many", data, timeout=timeout, version=version)

    def delete_many(self, keys, version=None):
        return self._dispatch("delete_many", keys, version=version)

    def incr(self, key, delta=1, version=None):
        return self._dispatch("incr", key, delta=delta, version=version)

    def decr(self, key, delta=1, version=None):
        return self._dispatch("decr", key, delta=delta, version=version)

    def touch(self, key, timeout=DEFAULT_TIMEOUT, version=None):
        return self._dispatch("touch", key, timeout=timeout, version=version)

    def has_key(self, key, version=None):
        return self._dispatch("has_key", key, version=version)

    def clear(self):
        return self._dispatch("clear")
