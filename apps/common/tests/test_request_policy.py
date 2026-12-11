from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import fakeredis
import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.http import HttpResponse
from django.test import RequestFactory, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from apps.common import request_policy as policy


@pytest.mark.parametrize(
    "method", ["POST", "PUT", "PATCH", "DELETE", "TRACE", "CONNECT"]
)
@override_settings(READ_ONLY_DEMO=True)
def test_read_only_demo_denies_all_mutation_methods(method):
    request = RequestFactory().generic(method, "/api/v1/orders/")
    response = policy.ReadOnlyDemoMiddleware(
        lambda r: pytest.fail("Handler must not run")
    )(request)
    assert response.status_code == 403
    assert b"read_only_demo" in response.content


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/reports/?output=csv",
        "/api/v1/reports/?format=SQL",
        "/admin/backup/",
        "/api/v1/exports/",
        "/api/v1/reports/?output=json&output=xlsx",
        "/api/v1/admin/themes/gallery/item/export.json/",
        "/api/v1/reports/export.csv/",
    ],
)
@override_settings(READ_ONLY_DEMO=True)
def test_read_only_demo_denies_export_reads(path):
    response = policy.ReadOnlyDemoMiddleware(
        lambda r: pytest.fail("Export must not run")
    )(RequestFactory().get(path))
    assert response.status_code == 403


@override_settings(READ_ONLY_DEMO=False)
def test_demo_default_off_leaves_mutations_available():
    assert (
        policy.ReadOnlyDemoMiddleware(lambda r: HttpResponse(status=201))(
            RequestFactory().post("/api/v1/example/")
        ).status_code
        == 201
    )


@pytest.mark.django_db
@override_settings(READ_ONLY_DEMO=True)
def test_read_only_sql_guard_allows_reads_and_blocks_lazy_get_writes():
    from apps.accounts.models import User

    before = User.objects.count()

    def accidental_write(request):
        User.objects.create(email="must-not-persist@example.invalid")
        return HttpResponse()

    with pytest.raises(PermissionDenied):
        with transaction.atomic():
            policy.ReadOnlyDemoMiddleware(accidental_write)(
                RequestFactory().get("/api/v1/example/")
            )
    assert User.objects.count() == before
    with connection.execute_wrapper(policy._deny_demo_writes):
        assert User.objects.count() == before


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO anything VALUES (1)",
        "DELETE FROM anything",
        "SELECT 1 INTO OUTFILE '/tmp/forbidden'",
        "SELECT 1 INTO DUMPFILE '/tmp/forbidden'",
        "WITH a AS (SELECT 1) DELETE FROM anything",
    ],
)
def test_demo_blocks_sql_writes_and_outfile(sql):
    with pytest.raises(PermissionDenied):
        policy._deny_demo_writes(
            lambda *a: pytest.fail("SQL executed"), sql, (), False, {}
        )


def test_demo_allows_transaction_control_for_read_only_handlers():
    for sql in (
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "START TRANSACTION",
        "SAVEPOINT read_test",
    ):
        assert policy._deny_demo_writes(lambda *args: True, sql, (), False, {})


@pytest.fixture
def bucket_store(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(
        policy,
        "cache",
        SimpleNamespace(
            make_key=lambda key: "policy-test:" + key,
            client=SimpleNamespace(get_client=lambda **kwargs: client),
        ),
    )
    return client


def request_for(user, path="/api/v1/products/"):
    token = AccessToken()
    token["user_id"] = user
    return RequestFactory().get(path, HTTP_AUTHORIZATION="Bearer " + str(token))


@override_settings(
    API_TOKEN_BUCKET_ENABLED=True,
    API_TOKEN_BUCKET_CAPACITY=2,
    API_TOKEN_BUCKET_REFILL_PER_SECOND=1,
    REDIS_URL="redis://test",
    DEBUG=False,
)
def test_user_read_buckets_are_isolated_and_refill(bucket_store):
    middleware = policy.TokenBucketMiddleware(lambda r: HttpResponse())
    assert middleware(request_for("one")).status_code == 200
    assert middleware(request_for("one", "/api/v1/orders/")).status_code == 200
    assert middleware(request_for("one")).status_code == 200
    denied = middleware(request_for("one"))
    assert denied.status_code == 429 and denied["Retry-After"] == "1"
    assert middleware(request_for("two")).status_code == 200
    for key in bucket_store.scan_iter():
        bucket_store.hincrbyfloat(key, "updated", -1.01)
    assert middleware(request_for("one")).status_code == 200


def test_shared_lua_bucket_has_atomic_concurrent_consumption(bucket_store):
    def consume(_):
        return bucket_store.eval(policy.TOKEN_BUCKET, 1, "concurrent", 4, 0.001)[0]

    with ThreadPoolExecutor(max_workers=20) as pool:
        assert sum(pool.map(consume, range(20))) == 4


@override_settings(
    API_TOKEN_BUCKET_ENABLED=True, REDIS_URL="", DEBUG=False, READ_ONLY_DEMO=True
)
def test_production_rate_limiter_fails_closed_without_shared_store():
    response = policy.TokenBucketMiddleware(
        lambda r: pytest.fail("Unprotected handler ran")
    )(RequestFactory().get("/api/v1/products/"))
    assert response.status_code == 503


@pytest.mark.django_db
@override_settings(
    API_TOKEN_BUCKET_ENABLED=True,
    REDIS_URL="",
    DEBUG=False,
    READ_ONLY_DEMO=False,
    API_TOKEN_BUCKET_CAPACITY=1,
    API_TOKEN_BUCKET_REFILL_PER_SECOND=1,
)
def test_redis_outage_keeps_database_api_available_with_shared_limit():
    middleware = policy.TokenBucketMiddleware(lambda r: HttpResponse())
    request = RequestFactory().get("/api/v1/products/", REMOTE_ADDR="192.0.2.245")
    first = middleware(request)
    assert first.status_code == 200
    assert first["X-RateLimit-Storage"] == "mysql-fallback"
    assert middleware(request).status_code == 429


@override_settings(
    API_TOKEN_BUCKET_ENABLED=True,
    REDIS_URL="",
    DEBUG=True,
    API_TOKEN_BUCKET_CAPACITY=1,
    API_TOKEN_BUCKET_REFILL_PER_SECOND=1,
)
def test_local_development_fallback_remains_bounded():
    policy._local.clear()
    middleware = policy.TokenBucketMiddleware(lambda r: HttpResponse())
    request = RequestFactory().get("/api/v1/products/", REMOTE_ADDR="192.0.2.123")
    assert middleware(request).status_code == 200
    response = middleware(request)
    assert response.status_code == 429
    assert response["X-RateLimit-Storage"] == "local-development"


@override_settings(API_TRUSTED_PROXY_CIDRS=[])
def test_untrusted_forwarded_ip_does_not_bypass_identity():
    request = RequestFactory().get(
        "/api/v1/products/",
        REMOTE_ADDR="192.0.2.8",
        HTTP_X_FORWARDED_FOR="198.51.100.9",
    )
    assert policy.client_identity(request) == "ip:192.0.2.8"


@override_settings(API_TRUSTED_PROXY_CIDRS=["127.0.0.0/8"])
def test_only_trusted_proxy_chain_is_removed():
    request = RequestFactory().get(
        "/api/v1/products/",
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_FORWARDED_FOR="198.51.100.9, 192.0.2.8",
    )
    assert policy.client_identity(request) == "ip:192.0.2.8"


def test_read_bucket_uses_route_template_not_object_id_or_query():
    first = RequestFactory().get(
        "/api/v1/products/00000000-0000-0000-0000-000000000001/?page=1"
    )
    second = RequestFactory().get(
        "/api/v1/products/00000000-0000-0000-0000-000000000002/?page=2"
    )
    assert ":read:" in policy.bucket_identity(first)
    assert policy.bucket_identity(first) == policy.bucket_identity(second)
    first.method = "POST"
    second.path = "/api/v1/orders/"
    second.method = "POST"
    assert policy.bucket_identity(first) == policy.bucket_identity(second)


@override_settings(API_TOKEN_BUCKET_ENABLED=True)
def test_branding_logo_does_not_consume_shared_budget():
    with patch.object(
        policy, "bucket_identity", side_effect=AssertionError("consumed")
    ):
        response = policy.TokenBucketMiddleware(lambda request: HttpResponse())(
            RequestFactory().get("/api/v1/storefront/branding/logo/")
        )
    assert response.status_code == 200
