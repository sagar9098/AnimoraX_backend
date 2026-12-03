import pytest
from django.core.cache import caches
from django.test.utils import override_settings


@pytest.fixture(autouse=True)
def baseline_role_groups(request):
    # Transactional flushes remove data-migration rows in reused MySQL test
    # databases. Restore role fixtures per DB test rather than relying on order.
    if (
        request.node.get_closest_marker("django_db")
        or "db" in request.fixturenames
        or "transactional_db" in request.fixturenames
    ):
        request.getfixturevalue("db")
        from django.contrib.auth.models import Group

        from apps.accounts.roles import DEFAULT_ROLE_NAMES

        for role in DEFAULT_ROLE_NAMES:
            Group.objects.get_or_create(name=role)


@pytest.fixture(scope="session")
def django_db_modify_db_settings():
    # Data migrations emit cache signals before function-scoped fixtures run.
    # Keep database bootstrap isolated from the live Redis service too.
    with override_settings(
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "test-database-bootstrap",
            }
        }
    ):
        yield


@pytest.fixture(autouse=True)
def isolated_api_cache(settings):
    # Production invalidates on commit; transaction-wrapped tests roll back.
    # Do not allow one test's public payloads to survive into another database.
    settings.API_CACHE_ENABLED = False
    # Rate-limit behavior has its own shared-store/concurrency checks. Ordinary
    # isolated business tests must not share the running demo's request budget.
    settings.API_TOKEN_BUCKET_ENABLED = False
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "isolated-unit-tests",
        }
    }
    for backend in caches.all():
        backend.clear()
    yield
