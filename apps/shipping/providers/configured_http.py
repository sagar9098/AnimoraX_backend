import base64
import binascii
import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request

from django.conf import settings

from apps.common.outbound import urlopen

from ..credentials import bridge_carrier_credentials
from ..credentials import payload as credential_payload
from .base import (
    BaseShippingProviderAdapter,
    ShipmentCancellationResult,
    ShipmentCreationResult,
    ShipmentTrackingResult,
    ShippingProviderError,
    ShippingRateResult,
)


def post_json(url, payload, headers, timeout):
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310
            body = response.read().decode("utf-8")
    except HTTPError as error:
        raise ShippingProviderError(f"http_{error.code}") from error
    except (TimeoutError, URLError) as error:
        raise ShippingProviderError("network_error") from error
    try:
        return json.loads(body) if body else {}
    except json.JSONDecodeError as error:
        raise ShippingProviderError("invalid_response") from error


class ConfiguredHTTPShippingAdapter(BaseShippingProviderAdapter):
    def __init__(self, transport=post_json):
        self.transport = transport

    def _endpoint(self, provider, key):
        endpoint = str(provider.configuration.get(key, ""))
        parsed = urlparse(endpoint)
        local = settings.DEBUG and parsed.hostname in {"localhost", "127.0.0.1"}
        if parsed.scheme != "https" and not local:
            raise ShippingProviderError("invalid_endpoint")
        return endpoint

    def _headers(self, provider):
        credential = credential_payload(provider)
        if provider.credential_env_var and not credential:
            raise ShippingProviderError("missing_credentials")
        headers = {"Content-Type": "application/json"}
        if credential:
            name = provider.configuration.get("auth_header", "Authorization")
            scheme = provider.configuration.get("auth_scheme", "Bearer")
            headers[name] = f"{scheme} {credential}".strip()
        return headers

    def _call(self, provider, endpoint_key, payload):
        timeout = min(
            int(provider.configuration.get("timeout_seconds", 10)),
            30,
        )
        carrier_credentials = bridge_carrier_credentials(provider)
        if carrier_credentials:
            payload = {**payload, "carrier_credentials": carrier_credentials}
        response = self.transport(
            self._endpoint(provider, endpoint_key),
            payload,
            self._headers(provider),
            timeout,
        )
        if not isinstance(response, dict):
            raise ShippingProviderError("invalid_response")
        if response.get("error") or response.get("success") is False:
            raise ShippingProviderError("provider_rejected")
        return response

    def _datetime(self, value):
        if not value:
            return None
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed

    def check_health(self, provider):
        endpoint = provider.configuration.get("health_endpoint")
        if not endpoint:
            return None
        response = self._call(provider, "health_endpoint", {})
        return isinstance(response, dict) and response.get("healthy") is True

    def get_rate(self, provider, request):
        from apps.shipping.services.packages import warehouse_address

        response = self._call(
            provider,
            "rate_endpoint",
            {
                "origin_postal_code": request.destination.get("postal_code")
                if request.reverse
                else request.warehouse.postal_code,
                "origin": request.destination
                if request.reverse
                else warehouse_address(request.warehouse),
                "destination": warehouse_address(request.warehouse)
                if request.reverse
                else request.destination,
                "weight": str(request.weight),
                "service_code": request.service_code,
                "length": str(request.length) if request.length else None,
                "width": str(request.width) if request.width else None,
                "height": str(request.height) if request.height else None,
                "declared_value": str(request.declared_value),
                "currency": request.currency,
                "cod": request.cod,
                "reverse": request.reverse,
                "account_reference": str(
                    getattr(provider, "shipping_account", "")
                    and provider.shipping_account.id
                ),
            },
        )
        serviceable_field = provider.configuration.get(
            "serviceable_field",
            "serviceable",
        )
        if not isinstance(response.get(serviceable_field), bool):
            raise ShippingProviderError("invalid_rate_response")
        if not response[serviceable_field]:
            return ShippingRateResult(
                serviceable=False,
                error_code=str(response.get("error_code", "not_serviceable")),
            )
        try:
            rate = Decimal(
                str(response[provider.configuration.get("rate_field", "rate")])
            )
            if not rate.is_finite() or rate < 0:
                raise ValueError
        except (KeyError, TypeError, ValueError, InvalidOperation) as error:
            raise ShippingProviderError("invalid_rate_response") from error
        return ShippingRateResult(
            serviceable=True,
            rate=rate,
            currency=str(response.get("currency", "INR")).upper(),
            estimated_days=response.get("estimated_days"),
            supports_cod=bool(response.get("supports_cod", provider.supports_cod)),
        )

    def create_shipment(self, provider, request):
        response = self._call(
            provider,
            "shipment_create_endpoint",
            {
                "idempotency_key": request.internal_shipment_id,
                "seller_order_number": request.seller_order.seller_order_number,
                "origin": request.origin
                or {
                    "address_line_1": request.warehouse.address_line_1,
                    "address_line_2": request.warehouse.address_line_2,
                    "city": request.warehouse.city,
                    "state": request.warehouse.state,
                    "postal_code": request.warehouse.postal_code,
                    "country_code": request.warehouse.country_code,
                },
                "destination": request.destination,
                "items": list(request.items),
                "packages": list(request.packages),
                "customs": request.customs or {},
                "service_code": request.service_code,
                "declared_value": str(request.declared_value),
                "cod": request.cod,
                "reverse": request.reverse,
            },
        )
        try:
            provider_shipment_id = response[
                provider.configuration.get(
                    "shipment_id_field",
                    "shipment_id",
                )
            ]
            tracking_number = response[
                provider.configuration.get(
                    "tracking_number_field",
                    "tracking_number",
                )
            ]
            if any(
                isinstance(value, bool)
                or not isinstance(value, (str, int))
                or not str(value).strip()
                for value in (provider_shipment_id, tracking_number)
            ):
                raise ValueError
            provider_shipment_id = str(provider_shipment_id)
            tracking_number = str(tracking_number)
        except (KeyError, TypeError, ValueError) as error:
            raise ShippingProviderError("invalid_shipment_response") from error
        estimated = response.get("estimated_delivery_at")
        content = b""
        if response.get("label_base64"):
            try:
                if len(response["label_base64"]) > 14_000_000:
                    raise ValueError
                content = base64.b64decode(response["label_base64"], validate=True)
                if not content.startswith(b"%PDF-"):
                    raise ValueError
            except (ValueError, TypeError, binascii.Error) as error:
                raise ShippingProviderError("invalid_label_content") from error
        return ShipmentCreationResult(
            provider_shipment_id=provider_shipment_id,
            tracking_number=tracking_number,
            status=str(response.get("status", "created")),
            label_url=str(response.get("label_url", "")),
            label_format=str(response.get("label_format", "pdf")),
            estimated_delivery_at=(self._datetime(estimated)),
            label_content=content,
        )

    def cancel_shipment(self, provider, shipment):
        response = self._call(
            provider,
            "shipment_cancel_endpoint",
            {
                "shipment_id": shipment.provider_shipment_id,
                "tracking_number": shipment.tracking_number,
            },
        )
        if response.get("status") not in {"cancelled", "canceled"}:
            raise ShippingProviderError("cancellation_unconfirmed")
        return ShipmentCancellationResult(status="cancelled")

    def track_shipment(self, provider, shipment):
        response = self._call(
            provider,
            "tracking_endpoint",
            {
                "shipment_id": shipment.provider_shipment_id,
                "tracking_number": shipment.tracking_number,
            },
        )
        occurred = response.get("occurred_at")
        if (
            not isinstance(response.get("status"), str)
            or not response["status"].strip()
        ):
            raise ShippingProviderError("invalid_tracking_response")
        return ShipmentTrackingResult(
            status=response["status"],
            occurred_at=(self._datetime(occurred) or datetime.now().astimezone()),
            provider_event_id=str(response.get("event_id", "")),
            location=str(response.get("location", "")),
            description=str(response.get("description", "")),
        )


class DelhiveryShippingAdapter(ConfiguredHTTPShippingAdapter):
    pass


class ShiprocketShippingAdapter(ConfiguredHTTPShippingAdapter):
    pass


class DTDCShippingAdapter(ConfiguredHTTPShippingAdapter):
    pass


class XpressBeesShippingAdapter(ConfiguredHTTPShippingAdapter):
    pass


class DHLExpressShippingAdapter(ConfiguredHTTPShippingAdapter):
    """DHL Express through the configured shipping HTTP bridge contract."""


class AustraliaPostShippingAdapter(ConfiguredHTTPShippingAdapter):
    """Australia Post through the configured shipping HTTP bridge contract."""


class CanadaPostShippingAdapter(ConfiguredHTTPShippingAdapter):
    """Canada Post through the configured shipping HTTP bridge contract."""


class USPSShippingAdapter(ConfiguredHTTPShippingAdapter):
    """USPS through the configured shipping HTTP bridge contract."""


class RoyalMailShippingAdapter(ConfiguredHTTPShippingAdapter):
    """Royal Mail through the configured shipping HTTP bridge contract."""


class EasyshipShippingAdapter(ConfiguredHTTPShippingAdapter):
    """Easyship through the configured shipping HTTP bridge contract."""


class ShippoShippingAdapter(ConfiguredHTTPShippingAdapter):
    """Shippo through the configured shipping HTTP bridge contract."""


class EasyPostShippingAdapter(ConfiguredHTTPShippingAdapter):
    """EasyPost through the configured shipping HTTP bridge contract."""


class SendcloudShippingAdapter(ConfiguredHTTPShippingAdapter):
    """Sendcloud through the configured shipping HTTP bridge contract."""
