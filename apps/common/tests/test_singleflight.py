import threading
import time
from concurrent.futures import ThreadPoolExecutor

import fakeredis
import pytest
from django.core.cache import cache, caches
from django.test import override_settings
from redis.exceptions import ConnectionError as RedisConnectionError

from apps.common.api_cache import POLICIES, CacheBusy, singleflight


@pytest.fixture
def redis_backend():
    server = fakeredis.FakeServer()
    config = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": "redis://localhost:6379/14",
            "KEY_PREFIX": "singleflight-tests",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "CONNECTION_POOL_KWARGS": {
                    "connection_class": fakeredis.FakeRedisConnection,
                    "server": server,
                },
            },
        }
    }
    with override_settings(
        CACHES=config, API_CACHE_LOCK_SECONDS=0.3, API_CACHE_WAIT_SECONDS=2
    ):
        cache.clear()
        yield server


def test_expired_key_has_only_one_loader_and_followers_wait(redis_backend):
    count = 0
    guard = threading.Lock()

    def loader():
        nonlocal count
        with guard:
            count += 1
        time.sleep(0.15)
        return {"version": count}

    for version in (1, 2):
        barrier = threading.Barrier(12)

        def request(barrier=barrier):
            barrier.wait()
            return singleflight("expiry-test", loader, 0.1)

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: request(), range(12)))
        assert count == version
        assert all(result[0] == {"version": version} for result in results)
        assert sum(result[1] == "MISS" for result in results) == 1
        time.sleep(0.13)


def test_long_loader_renews_lease_and_cannot_be_duplicated(redis_backend):
    count = 0

    def loader():
        nonlocal count
        count += 1
        time.sleep(0.8)
        return "result"

    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(singleflight, "long-load", loader, 10)
        time.sleep(0.4)
        follower = pool.submit(singleflight, "long-load", loader, 10)
        assert leader.result()[0] == follower.result()[0] == "result"
    assert count == 1


def test_wait_timeout_does_not_launch_another_loader(redis_backend):
    started = threading.Event()
    release = threading.Event()

    def loader():
        started.set()
        release.wait(2)
        return "done"

    with ThreadPoolExecutor(max_workers=1) as pool:
        leader = pool.submit(singleflight, "timeout", loader, 10)
        started.wait(1)
        try:
            with override_settings(API_CACHE_WAIT_SECONDS=0.05):
                with pytest.raises(CacheBusy):
                    singleflight("timeout", lambda: pytest.fail("Follower loaded"), 10)
        finally:
            release.set()
        assert leader.result()[0] == "done"


def test_failed_leader_releases_lock_and_retry_recovers(redis_backend):
    def loader():
        raise ValueError("database failed")

    with pytest.raises(ValueError):
        singleflight("failure", loader, 10)
    assert singleflight("failure", lambda: "recovered", 10)[0] == "recovered"


def test_redis_failure_does_not_fall_through_to_database(
    redis_backend, monkeypatch, settings
):
    settings.API_CACHE_DB_FALLBACK = False
    monkeypatch.setattr(
        caches["default"],
        "get",
        lambda *args: (_ for _ in ()).throw(RedisConnectionError("down")),
    )
    with pytest.raises(CacheBusy):
        singleflight("offline", lambda: pytest.fail("No database fallback"), 10)


def test_policy_base_ttls_are_distinct():
    assert len(POLICIES.values()) == len(set(POLICIES.values()))


def test_lost_lock_cannot_publish_or_delete_new_owners_lease(redis_backend):
    from apps.common.api_cache import _redis_client

    redis = _redis_client()
    key = "replaced-owner"
    lock = cache.make_key(key + ":refresh")

    def loader():
        redis.set(lock, "new-owner", px=10000)
        return "old-stale-result"

    with pytest.raises(CacheBusy):
        singleflight(key, loader, 10)
    assert cache.get(key) is None
    assert redis.get(lock) == b"new-owner"
