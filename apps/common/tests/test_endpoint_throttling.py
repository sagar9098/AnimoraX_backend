from types import SimpleNamespace

from apps.common.throttling import EndpointUserRateThrottle


def test_guest_does_not_consume_shared_user_budget():
    request = SimpleNamespace(user=SimpleNamespace(is_authenticated=False))
    assert EndpointUserRateThrottle().get_cache_key(request, object()) is None


def test_authenticated_reads_are_isolated_but_writes_share_budget():
    request = SimpleNamespace(user=SimpleNamespace(is_authenticated=True, pk=7), method="GET")
    throttle = EndpointUserRateThrottle()
    first = SimpleNamespace(action="list")
    second = SimpleNamespace(action="retrieve")
    assert throttle.get_cache_key(request, first) != throttle.get_cache_key(request, second)
    request.method = "POST"
    assert throttle.get_cache_key(request, first) == throttle.get_cache_key(request, second)
