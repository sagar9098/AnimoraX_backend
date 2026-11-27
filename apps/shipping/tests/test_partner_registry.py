import pytest

from apps.shipping.providers.configured_http import ConfiguredHTTPShippingAdapter
from apps.shipping.providers.registry import registry


@pytest.mark.parametrize(
    "code",
    (
        "australia_post",
        "canada_post",
        "usps",
        "royal_mail",
        "easyship",
        "shippo",
        "easypost",
        "sendcloud",
    ),
)
def test_delivery_partner_is_available_to_provider_selection(code):
    assert isinstance(registry.get(code), ConfiguredHTTPShippingAdapter)
