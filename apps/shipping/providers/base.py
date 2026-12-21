from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


class ShippingProviderError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ShippingRequest:
    warehouse: object
    destination: dict
    weight: Decimal
    length: Decimal | None = None
    width: Decimal | None = None
    height: Decimal | None = None
    declared_value: Decimal = Decimal("0.00")
    cod: bool = False
    reverse: bool = False
    service_code: str = ""
    currency: str = "INR"
    items: tuple = ()


@dataclass(frozen=True)
class ShippingRateResult:
    serviceable: bool
    rate: Decimal | None = None
    currency: str = "INR"
    estimated_days: int | None = None
    supports_cod: bool = False
    error_code: str = ""


@dataclass(frozen=True)
class ShipmentRequest:
    internal_shipment_id: str
    seller_order: object
    warehouse: object
    destination: dict
    items: tuple
    declared_value: Decimal
    cod: bool = False
    origin: dict | None = None
    reverse: bool = False
    packages: tuple = ()
    customs: dict | None = None
    service_code: str = ""


@dataclass(frozen=True)
class ShipmentCreationResult:
    provider_shipment_id: str
    tracking_number: str
    status: str = "created"
    label_url: str = ""
    label_format: str = "pdf"
    estimated_delivery_at: datetime | None = None
    label_content: bytes = b""


@dataclass(frozen=True)
class ShipmentCancellationResult:
    status: str


@dataclass(frozen=True)
class ShipmentTrackingResult:
    status: str
    occurred_at: datetime
    provider_event_id: str = ""
    location: str = ""
    description: str = ""


class BaseShippingProviderAdapter:
    def check_health(self, provider):
        raise NotImplementedError

    def get_rate(self, provider, request):
        raise NotImplementedError

    def create_shipment(self, provider, request):
        raise NotImplementedError

    def cancel_shipment(self, provider, shipment):
        raise NotImplementedError

    def track_shipment(self, provider, shipment):
        raise NotImplementedError
