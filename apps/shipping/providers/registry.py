from .configured_http import (
    AustraliaPostShippingAdapter,
    CanadaPostShippingAdapter,
    ConfiguredHTTPShippingAdapter,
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
from .manual import ManualShippingAdapter


class ShippingProviderRegistry:
    def __init__(self):
        self._adapters = {}

    def register(self, code, adapter):
        self._adapters[code] = adapter

    def get(self, code):
        try:
            return self._adapters[code]
        except KeyError as error:
            raise LookupError(f"Unknown shipping adapter: {code}") from error


registry = ShippingProviderRegistry()
registry.register("manual", ManualShippingAdapter())
registry.register("custom_http", ConfiguredHTTPShippingAdapter())
registry.register("delhivery", DelhiveryShippingAdapter())
registry.register("shiprocket", ShiprocketShippingAdapter())
registry.register("dtdc", DTDCShippingAdapter())
registry.register("xpressbees", XpressBeesShippingAdapter())
registry.register("dhl_express", DHLExpressShippingAdapter())
registry.register("australia_post", AustraliaPostShippingAdapter())
registry.register("canada_post", CanadaPostShippingAdapter())
registry.register("usps", USPSShippingAdapter())
registry.register("royal_mail", RoyalMailShippingAdapter())
registry.register("easyship", EasyshipShippingAdapter())
registry.register("shippo", ShippoShippingAdapter())
registry.register("easypost", EasyPostShippingAdapter())
registry.register("sendcloud", SendcloudShippingAdapter())
