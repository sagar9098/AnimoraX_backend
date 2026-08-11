import pytest

from apps.accounts.otp.models import OTPProvider, OTPProviderRule
from apps.accounts.otp.services.provider_selector import select_otp_providers

pytestmark = pytest.mark.django_db


def create_provider(code, *, is_default=False, priority=100):
    return OTPProvider.objects.create(
        name=code.title(),
        code=code,
        adapter_code="test_adapter",
        is_default=is_default,
        priority=priority,
    )


def test_country_default_resolves_before_global_default():
    global_provider = create_provider(
        "global",
        is_default=True,
        priority=10,
    )
    india_provider = create_provider("india", priority=50)
    OTPProviderRule.objects.create(
        provider=india_provider,
        country_code="in",
        is_default=True,
        priority=10,
    )

    selected = select_otp_providers("IN")

    assert selected[:2] == [india_provider, global_provider]


def test_country_rule_does_not_change_other_country_selection():
    global_provider = create_provider(
        "global",
        is_default=True,
        priority=10,
    )
    india_provider = create_provider("india", priority=50)
    OTPProviderRule.objects.create(
        provider=india_provider,
        country_code="IN",
        is_default=True,
        priority=10,
    )

    selected = select_otp_providers("US")

    assert selected[0] == global_provider
    assert india_provider in selected


def test_country_rule_normalizes_country_code_on_save():
    provider = create_provider("india")

    rule = OTPProviderRule.objects.create(
        provider=provider,
        country_code="in",
    )

    assert rule.country_code == "IN"
