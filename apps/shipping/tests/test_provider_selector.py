from decimal import Decimal

import pytest

from apps.accounts.models import User
from apps.inventory.models import Warehouse
from apps.shipping.models import (
    ShippingPlatformSettings,
    ShippingProvider,
    ShippingProviderAttempt,
    ShippingProviderRule,
)
from apps.shipping.providers.base import ShippingRateResult, ShippingRequest
from apps.shipping.providers.configured_http import (
    AustraliaPostShippingAdapter,
    CanadaPostShippingAdapter,
    DelhiveryShippingAdapter,
    DHLExpressShippingAdapter,
    DTDCShippingAdapter,
    EasyPostShippingAdapter,
    EasyshipShippingAdapter,
    RoyalMailShippingAdapter,
    SendcloudShippingAdapter,
    ShippoShippingAdapter,
    ShiprocketShippingAdapter,
    USPSShippingAdapter,
    XpressBeesShippingAdapter,
)
from apps.shipping.providers.registry import ShippingProviderRegistry
from apps.shipping.services.provider_selector import (
    NoShippingProviderAvailable,
    select_shipping_quote,
)

pytestmark = pytest.mark.django_db


class FakeAdapter:
    def __init__(self, result=None, healthy=True, error=None):
        self.result = result
        self.healthy = healthy
        self.error = error

    def check_health(self, provider):
        if self.error:
            raise self.error
        return self.healthy

    def get_rate(self, provider, request):
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def shipping_setup():
    seller = User.objects.create_user(
        email="shipping-seller@example.com",
        password="Strong-test-password-123",
    )
    warehouse = Warehouse.objects.create(
        seller=seller,
        name="Shipping origin",
        code="shipping-origin",
        address_line_1="1 Origin Road",
        city="Jaipur",
        state="Rajasthan",
        postal_code="302001",
        country_code="IN",
        is_default=True,
    )
    return seller, warehouse


def destination():
    return {
        "country_code": "IN",
        "state": "Rajasthan",
        "city": "Udaipur",
        "postal_code": "313001",
    }


@pytest.mark.parametrize(
    "adapter_class",
    (
        DelhiveryShippingAdapter,
        ShiprocketShippingAdapter,
        DTDCShippingAdapter,
        XpressBeesShippingAdapter,
        DHLExpressShippingAdapter,
        AustraliaPostShippingAdapter,
        CanadaPostShippingAdapter,
        USPSShippingAdapter,
        RoyalMailShippingAdapter,
        EasyshipShippingAdapter,
        ShippoShippingAdapter,
        EasyPostShippingAdapter,
        SendcloudShippingAdapter,
    ),
)
def test_named_http_adapters_use_environment_credentials(
    shipping_setup,
    monkeypatch,
    adapter_class,
):
    _, warehouse = shipping_setup
    provider = ShippingProvider.objects.create(
        name=f"{adapter_class.__name__} provider",
        code=adapter_class.__name__.replace("ShippingAdapter", "").lower(),
        adapter_code="test-http",
        configuration={"rate_endpoint": "https://shipping.example.com/rate"},
        credential_env_var="TEST_SHIPPING_TOKEN",
    )
    monkeypatch.setenv("TEST_SHIPPING_TOKEN", "environment-secret")
    captured = {}

    def transport(url, payload, headers, timeout):
        captured.update(
            url=url,
            payload=payload,
            headers=headers,
            timeout=timeout,
        )
        return {
            "serviceable": True,
            "rate": "42.50",
            "currency": "INR",
            "estimated_days": 3,
        }

    result = adapter_class(transport=transport).get_rate(
        provider,
        ShippingRequest(
            warehouse=warehouse,
            destination=destination(),
            weight=Decimal("1.500"),
        ),
    )

    assert result.serviceable is True
    assert result.rate == Decimal("42.50")
    assert captured["headers"]["Authorization"] == "Bearer environment-secret"
    assert "environment-secret" not in captured["payload"].values()


def test_postal_default_falls_back_and_records_every_attempt(shipping_setup):
    _, warehouse = shipping_setup
    postal = ShippingProvider.objects.create(
        name="Postal default",
        code="postal",
        adapter_code="postal-fake",
        priority=50,
    )
    fallback = ShippingProvider.objects.create(
        name="Fallback",
        code="fallback",
        adapter_code="fallback-fake",
        priority=1,
        is_global_default=True,
    )
    ShippingProviderRule.objects.create(
        provider=postal,
        scope=ShippingProviderRule.Scope.POSTAL_CODE,
        location_value="313001",
    )
    registry = ShippingProviderRegistry()
    registry.register(
        "postal-fake",
        FakeAdapter(
            ShippingRateResult(
                serviceable=False,
                error_code="remote_area",
            )
        ),
    )
    registry.register(
        "fallback-fake",
        FakeAdapter(
            ShippingRateResult(
                serviceable=True,
                rate=Decimal("75.00"),
                estimated_days=4,
            )
        ),
    )

    quote = select_shipping_quote(
        warehouse=warehouse,
        destination=destination(),
        weight="2.000",
        adapter_registry=registry,
    )

    assert quote.provider == fallback
    assert quote.selection_reason == "global_default"
    # Windows can give both attempts identical timestamps; verify the provider
    # outcomes without depending on database tie ordering.
    attempts_by_provider = {
        attempt.provider_id: attempt
        for attempt in ShippingProviderAttempt.objects.all()
    }
    attempts = [attempts_by_provider[postal.id], attempts_by_provider[fallback.id]]
    assert len(attempts_by_provider) == 2
    assert [attempt.provider for attempt in attempts] == [postal, fallback]
    assert [attempt.outcome for attempt in attempts] == [
        ShippingProviderAttempt.Outcome.NOT_SERVICEABLE,
        ShippingProviderAttempt.Outcome.SELECTED,
    ]
    assert attempts[0].safe_error_code == "remote_area"
    assert attempts[0].request_id == attempts[1].request_id == quote.request_id


def test_serviceable_postal_default_beats_global_priority(shipping_setup):
    _, warehouse = shipping_setup
    postal = ShippingProvider.objects.create(
        name="Specific postal",
        code="specific-postal",
        adapter_code="postal",
        priority=100,
    )
    ShippingProvider.objects.create(
        name="Fast global",
        code="fast-global",
        adapter_code="global",
        priority=1,
        is_global_default=True,
    )
    ShippingProviderRule.objects.create(
        provider=postal,
        scope=ShippingProviderRule.Scope.POSTAL_CODE,
        location_value="313001",
    )
    registry = ShippingProviderRegistry()
    registry.register(
        "postal",
        FakeAdapter(ShippingRateResult(serviceable=True, rate=Decimal("100.00"))),
    )
    registry.register(
        "global",
        FakeAdapter(ShippingRateResult(serviceable=True, rate=Decimal("50.00"))),
    )

    quote = select_shipping_quote(
        warehouse=warehouse,
        destination=destination(),
        weight="1.000",
        adapter_registry=registry,
    )

    assert quote.provider == postal
    assert quote.selection_reason == "postal_code_default"
    assert ShippingProviderAttempt.objects.count() == 1


def test_capability_and_health_failures_continue_to_fallback(shipping_setup):
    _, warehouse = shipping_setup
    no_cod = ShippingProvider.objects.create(
        name="No COD",
        code="no-cod",
        adapter_code="unused",
        priority=1,
        is_global_default=True,
    )
    unhealthy = ShippingProvider.objects.create(
        name="Unhealthy",
        code="unhealthy",
        adapter_code="unhealthy",
        priority=2,
        supports_cod=True,
    )
    fallback = ShippingProvider.objects.create(
        name="COD fallback",
        code="cod-fallback",
        adapter_code="healthy",
        priority=3,
        supports_cod=True,
    )
    registry = ShippingProviderRegistry()
    registry.register("unhealthy", FakeAdapter(healthy=False))
    registry.register(
        "healthy",
        FakeAdapter(
            ShippingRateResult(
                serviceable=True,
                rate=Decimal("90.00"),
                supports_cod=True,
            )
        ),
    )

    quote = select_shipping_quote(
        warehouse=warehouse,
        destination=destination(),
        weight="1.000",
        cod=True,
        adapter_registry=registry,
    )

    assert quote.provider == fallback
    assert sorted(
        ShippingProviderAttempt.objects.values_list("outcome", flat=True)
    ) == [
        "selected",
        "unhealthy",
        "unsupported",
    ]
    no_cod.refresh_from_db()
    unhealthy.refresh_from_db()
    assert no_cod.health_status == ShippingProvider.Health.UNKNOWN
    assert unhealthy.health_status == ShippingProvider.Health.DOWN


def test_lowest_rate_strategy_evaluates_all_fallbacks(shipping_setup):
    _, warehouse = shipping_setup
    expensive = ShippingProvider.objects.create(
        name="Expensive priority",
        code="expensive",
        adapter_code="expensive",
        priority=1,
    )
    cheap = ShippingProvider.objects.create(
        name="Cheap fallback",
        code="cheap",
        adapter_code="cheap",
        priority=2,
    )
    ShippingPlatformSettings.objects.create(
        fallback_strategy=ShippingPlatformSettings.Strategy.LOWEST_RATE,
        quote_ttl_minutes=30,
    )
    registry = ShippingProviderRegistry()
    registry.register(
        "expensive",
        FakeAdapter(ShippingRateResult(serviceable=True, rate=Decimal("100.00"))),
    )
    registry.register(
        "cheap",
        FakeAdapter(ShippingRateResult(serviceable=True, rate=Decimal("60.00"))),
    )

    quote = select_shipping_quote(
        warehouse=warehouse,
        destination=destination(),
        weight="1.000",
        adapter_registry=registry,
    )

    assert quote.provider == cheap
    assert quote.selection_reason == "priority_fallback:lowest_rate"
    assert set(
        ShippingProviderAttempt.objects.values_list(
            "provider",
            "outcome",
        )
    ) == {(expensive.id, "available"), (cheap.id, "selected")}
    assert 29 <= (quote.expires_at - quote.created_at).total_seconds() / 60 <= 30


def test_provider_attempt_and_quote_history_are_immutable(shipping_setup):
    _, warehouse = shipping_setup
    ShippingProvider.objects.create(
        name="History provider",
        code="history",
        adapter_code="history",
        is_global_default=True,
    )
    registry = ShippingProviderRegistry()
    registry.register(
        "history",
        FakeAdapter(
            ShippingRateResult(
                serviceable=True,
                rate=Decimal("50.00"),
            )
        ),
    )
    quote = select_shipping_quote(
        warehouse=warehouse,
        destination=destination(),
        weight="1.000",
        adapter_registry=registry,
    )
    attempt = ShippingProviderAttempt.objects.get()

    with pytest.raises(TypeError, match="immutable"):
        attempt.save()
    with pytest.raises(TypeError, match="immutable"):
        quote.save()


def test_no_provider_commits_safe_failure_attempts(shipping_setup):
    _, warehouse = shipping_setup
    ShippingProvider.objects.create(
        name="Broken provider",
        code="broken",
        adapter_code="broken",
        is_global_default=True,
    )
    registry = ShippingProviderRegistry()
    registry.register("broken", FakeAdapter(error=RuntimeError("secret detail")))

    with pytest.raises(NoShippingProviderAvailable):
        select_shipping_quote(
            warehouse=warehouse,
            destination=destination(),
            weight="1.000",
            adapter_registry=registry,
        )

    attempt = ShippingProviderAttempt.objects.get()
    assert attempt.outcome == ShippingProviderAttempt.Outcome.ERROR
    assert attempt.safe_error_code == "provider_error"
