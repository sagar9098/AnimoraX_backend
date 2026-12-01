import pytest
from django.core.cache import caches
from django.test.utils import override_settings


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
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "isolated-unit-tests",
        }
    }
    for backend in caches.all():
        backend.clear()
    yield
