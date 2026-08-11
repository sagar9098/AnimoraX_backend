from .configured_http import (
    ConfiguredHTTPShippingAdapter,
    DelhiveryShippingAdapter,
    DTDCShippingAdapter,
    ShiprocketShippingAdapter,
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
