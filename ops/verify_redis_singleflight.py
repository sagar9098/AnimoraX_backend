"""Run a live cross-process expiry test against the configured Redis database."""

import multiprocessing
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def worker(key, counter, barrier, output):
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
    import django

    django.setup()
    from django.core.cache import cache

    from apps.common.api_cache import singleflight

    redis = cache.client.get_client(write=True)

    def load():
        generation = redis.incr(counter)
        time.sleep(0.3)
        return generation

    try:
        barrier.wait(timeout=30)
        value, outcome = singleflight(key, load, 1)
        output.put((value, outcome))
    except Exception as error:
        output.put((None, type(error).__name__))


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
    import django

    django.setup()
    from django.conf import settings
    from django.core.cache import cache

    if not settings.REDIS_URL:
        raise SystemExit("Configure REDIS_URL before running this live test.")
    redis = cache.client.get_client(write=True)
    assert redis.ping()
    key = "live-singleflight-" + uuid.uuid4().hex
    counter = cache.make_key(key + ":load-count")
    context = multiprocessing.get_context("spawn")
    try:
        for expected in (1, 2):
            barrier, output = context.Barrier(8), context.Queue()
            processes = [
                context.Process(target=worker, args=(key, counter, barrier, output))
                for _ in range(8)
            ]
            for process in processes:
                process.start()
            results = [output.get(timeout=45) for _ in processes]
            for process in processes:
                process.join(timeout=5)
                assert process.exitcode == 0
            assert int(redis.get(counter)) == expected, results
            assert all(value == expected for value, _ in results), results
            assert sum(outcome == "MISS" for _, outcome in results) == 1, results
            print(f"Round {expected}: 8 processes, 1 refresh, 7 shared results")
            time.sleep(1.1)
    finally:
        redis.delete(counter, cache.make_key(key), cache.make_key(key + ":refresh"))


if __name__ == "__main__":
    main()
