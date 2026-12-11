from types import SimpleNamespace
from unittest.mock import patch

import pytest
from rest_framework.response import Response

from apps.common.api_cache import CacheBusy, response_cache


@pytest.fixture(autouse=True)
def enable_cache(settings):
    settings.API_CACHE_ENABLED = True


def request():
    return SimpleNamespace(
        method="GET",
        path="/api/v1/example/",
        query_params={},
        headers={},
        get_host=lambda: "testserver",
    )


def test_public_configuration_uses_snapshot_during_refresh():
    snapshot = {"data": {"name": "Store"}, "status": 200, "headers": {}, "ttl": 30}
    with (
        patch("apps.common.api_cache.generation", return_value=1),
        patch("apps.common.api_cache.singleflight", side_effect=CacheBusy),
        patch("apps.common.api_cache.cache.get", return_value=snapshot),
    ):
        response = response_cache(request(), lambda: Response({}), "branding")
    assert response.data == snapshot["data"]
    assert response["X-API-Cache"] == "STALE"


@pytest.mark.parametrize(
    "policy", ["product_detail", "products_list", "homepage", "offers"]
)
def test_stock_prices_and_schedules_do_not_use_stale_snapshot(policy):
    with (
        patch("apps.common.api_cache.generation", return_value=1),
        patch("apps.common.api_cache.singleflight", side_effect=CacheBusy),
        patch("apps.common.api_cache.cache.get") as lookup,
    ):
        with pytest.raises(CacheBusy):
            response_cache(request(), lambda: Response({}), policy)
        lookup.assert_not_called()
