from decimal import Decimal
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError

from apps.engagement.preferences import notification_allowed, template_category
from apps.marketplace.currency_conversion import (
    ConversionSerializer,
    validate_rates,
)
from apps.marketplace.customer_segments import validate_segment_filters
from apps.marketplace.serializers import BroadcastSerializer


@pytest.mark.parametrize(
    "filters",
    [
        [],
        {"sql": "x"},
        {"category_slugs": "fashion"},
        {"cities": [""]},
        {"inactive_days": True},
        {"joined_days": 0},
        {"min_spend": "NaN"},
        {"max_spend": "-1"},
        {"min_spend": "50", "max_spend": "1"},
    ],
)
def test_rejects_invalid_segment_filters(filters):
    with pytest.raises(ValidationError):
        validate_segment_filters(filters)


def test_accepts_combined_segment_filters():
    values = {
        "cities": ["Indore"],
        "category_slugs": ["fashion"],
        "min_spend": "100",
        "inactive_days": 30,
        "joined_days": 365,
    }
    assert validate_segment_filters(values) == values


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"base": "INR", "rates": {"USD": 0}},
        {"base": "USD", "rates": {"EUR": "NaN"}},
        {"base": "USD", "rates": {"USD": 2}},
        {"base": "USD", "rates": {"usd": 1}},
        {"base": "USD", "rates": {"EUR": "1e30"}},
    ],
)
def test_invalid_rates_rejected(payload):
    with pytest.raises(ValidationError):
        validate_rates(payload, "USD")


def test_rate_direction_and_precision():
    assert validate_rates({"base": "USD", "rates": {"USD": 1, "EUR": "0.92"}}, "USD")[
        "EUR"
    ] == Decimal("0.9200000000")


def test_campaign_preference_category_matches_app_choices():
    template = SimpleNamespace(
        code="broadcast-uuid", preference_category="price_drop", channel="push"
    )
    assert template_category(template) == "price_drop"
    assert not notification_allowed("unused", template, {"push": {"price_drop": False}})
    assert notification_allowed("unused", template, {"push": {"price_drop": True}})


def test_recipient_id_validation():
    serializer = BroadcastSerializer()
    with pytest.raises(ValidationError):
        serializer.validate_recipient_ids(["not-a-uuid"])
    assert serializer.validate_recipient_ids(
        ["00000000-0000-0000-0000-000000000001"] * 2
    ) == ["00000000-0000-0000-0000-000000000001"]


def test_invalid_category_rejected():
    with pytest.raises(ValidationError):
        BroadcastSerializer().validate_preference_category("force-send")


def test_provider_credentials_never_accept_raw_secret():
    serializer = ConversionSerializer()
    with pytest.raises(ValidationError):
        serializer.validate_token_env_var("my-secret-token")
    assert (
        serializer.validate_token_env_var("EXCHANGE_API_TOKEN") == "EXCHANGE_API_TOKEN"
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://localhost/rates",
        "https://user:pass@example.com/rates",
    ],
)
def test_provider_url_restrictions(url):
    with pytest.raises(ValidationError):
        ConversionSerializer().validate_provider_url(url)
