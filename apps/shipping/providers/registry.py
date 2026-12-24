from .australia_post import NativeAustraliaPostAdapter
from .canada_post import NativeCanadaPostAdapter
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
from .delhivery import NativeDelhiveryAdapter
from .dhl import NativeDHLExpressAdapter
from .easypost import NativeEasyPostAdapter
from .easyship import NativeEasyshipAdapter
from .manual import ManualShippingAdapter
from .royal_mail import NativeRoyalMailAdapter
from .sendcloud import NativeSendcloudAdapter
from .shippo import NativeShippoAdapter
from .shiprocket import NativeShiprocketAdapter
from .usps import NativeUSPSAdapter


class ShippingProviderRegistry:
    def __init__(self):
        self._adapters = {}

    def register(self, code, adapter):
        self._adapters[code] = adapter

    def codes(self):
        return tuple(self._adapters)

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
registry.register("shiprocket_native", NativeShiprocketAdapter())
registry.register("dtdc", DTDCShippingAdapter())
registry.register("xpressbees", XpressBeesShippingAdapter())
registry.register("dhl_express", DHLExpressShippingAdapter())
registry.register("dhl_express_native", NativeDHLExpressAdapter())
registry.register("australia_post", AustraliaPostShippingAdapter())
registry.register("australia_post_native", NativeAustraliaPostAdapter())
registry.register("canada_post", CanadaPostShippingAdapter())
registry.register("usps", USPSShippingAdapter())
registry.register("royal_mail", RoyalMailShippingAdapter())
registry.register("easyship", EasyshipShippingAdapter())
registry.register("easyship_native", NativeEasyshipAdapter())
registry.register("shippo", ShippoShippingAdapter())
registry.register("shippo_native", NativeShippoAdapter())
registry.register("easypost", EasyPostShippingAdapter())
registry.register("easypost_native", NativeEasyPostAdapter())
registry.register("sendcloud", SendcloudShippingAdapter())

registry.register("delhivery_native", NativeDelhiveryAdapter())
registry.register("sendcloud_native", NativeSendcloudAdapter())

registry.register("canada_post_native", NativeCanadaPostAdapter())
registry.register("royal_mail_native", NativeRoyalMailAdapter())
registry.register("usps_native", NativeUSPSAdapter())
