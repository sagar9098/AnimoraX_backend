"""Sendcloud v3 direct API: quotes, synchronous labels, cancellation and polling."""

import base64
import binascii
import hashlib
import json
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..credentials import values
from ..services.packages import warehouse_address
from .base import (
    BaseShippingProviderAdapter,
    ShipmentCancellationResult,
    ShipmentCreationResult,
    ShipmentTrackingResult,
    ShippingProviderError,
    ShippingRateResult,
)
from .carrier_http import request_pdf
from .easypost import positive
from .native import BookingJournal, request_json


def sendcloud_address(source):
    result = {
        key: str(source.get(key, ""))
        for key in (
            "address_line_1",
            "address_line_2",
            "city",
            "postal_code",
            "country_code",
        )
    }
    result.update(
        name=source.get("recipient_name", ""),
        phone_number=source.get("mobile_number", ""),
        email=source.get("email", ""),
    )
    if source.get("state"):
        result["state_province_code"] = source["state"]
    if not all(
        result.get(key)
        for key in ("name", "address_line_1", "city", "postal_code", "country_code")
    ):
        raise ShippingProviderError("complete_shipping_address_required")
    return result


class NativeSendcloudAdapter(BaseShippingProviderAdapter):
    base_url = "https://panel.sendcloud.sc/api/v3/"
    statuses = {
        "READY_TO_SEND": "label_ready",
        "DELIVERED": "delivered",
        "CANCELLED": "cancelled",
        "IN_TRANSIT": "in_transit",
        "OUT_FOR_DELIVERY": "out_for_delivery",
        "DELIVERY_ATTEMPT_FAILED": "delivery_failed",
    }

    def __init__(
        self,
        transport=None,
        journal_factory=BookingJournal,
        label_transport=request_pdf,
    ):
        self.transport = transport or request_json
        self.label_transport = label_transport
        self.journal_factory = journal_factory

    def _call(self, provider, method, path, payload=None):
        credentials = values(provider, "sendcloud_native")
        if not credentials.get("public_key") or not credentials.get("private_key"):
            raise ShippingProviderError("missing_credentials")
        auth = base64.b64encode(
            (credentials["public_key"] + ":" + credentials["private_key"]).encode()
        ).decode()
        code, result = self.transport(
            method, self.base_url + path, payload, {"Authorization": "Basic " + auth}
        )
        if result.get("errors"):
            raise ShippingProviderError("provider_rejected")
        return code, result

    def check_health(self, provider):
        _, result = self._call(provider, "GET", "shipments", {"page_size": 1})
        if not isinstance(result.get("data"), list):
            raise ShippingProviderError("invalid_health_response")
        return True

    @staticmethod
    def _parcel(package):
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        dims = package.get("dimensions", {})
        return {
            "weight": {"value": str(positive(package.get("weight"))), "unit": "kg"},
            "dimensions": {
                **{
                    key: str(positive(dims.get(key)))
                    for key in ("length", "width", "height")
                },
                "unit": "cm",
            },
        }

    @staticmethod
    def _scope(origin, destination, cod=False, reverse=False):
        if cod or reverse:
            raise ShippingProviderError("cod_or_reverse_not_supported_by_adapter")
        # Cross-border customs need separate carrier declarations.
        if (
            origin.get("country_code", "").upper()
            != destination.get("country_code", "").upper()
        ):
            raise ShippingProviderError("domestic_shipping_only")

    def get_rate(self, provider, request):
        origin = warehouse_address(request.warehouse)
        self._scope(origin, request.destination, request.cod, request.reverse)
        package = {
            "weight": request.weight,
            "dimensions": {
                "length": request.length,
                "width": request.width,
                "height": request.height,
            },
        }
        body = {
            "from_address": sendcloud_address(origin),
            "to_address": sendcloud_address(request.destination),
            "parcels": [self._parcel(package)],
            "calculate_quotes": True,
        }
        service = request.service_code or provider.configuration.get(
            "shipping_option_code"
        )
        if not service:
            raise ShippingProviderError("shipping_option_code_required")
        body["shipping_option_code"] = service
        if provider.configuration.get("contract_id"):
            body["contract_id"] = int(provider.configuration["contract_id"])
        _, result = self._call(provider, "POST", "shipping-options", body)
        rates = []
        for option in result.get("data") or []:
            if option.get("quote_error") or (service and option.get("code") != service):
                continue
            for rate in option.get("quotes") or []:
                total = (rate.get("price") or {}).get("total") or {}
                if total.get("currency", "").upper() != request.currency.upper():
                    continue
                try:
                    amount = Decimal(str(total["value"]))
                    if amount.is_finite() and amount >= 0:
                        rates.append(amount)
                except (KeyError, TypeError, InvalidOperation):
                    continue
        return ShippingRateResult(
            bool(rates),
            min(rates) if rates else None,
            request.currency,
            error_code="" if rates else "no_matching_rate",
        )

    def create_shipment(self, provider, request):
        origin = request.origin or warehouse_address(request.warehouse)
        self._scope(origin, request.destination, request.cod, request.reverse)
        if len(request.packages) != 1:
            raise ShippingProviderError("single_parcel_required")
        service = request.service_code or provider.configuration.get(
            "shipping_option_code"
        )
        if not service:
            raise ShippingProviderError("shipping_option_code_required")
        properties = {"shipping_option_code": service}
        if provider.configuration.get("contract_id"):
            properties["contract_id"] = int(provider.configuration["contract_id"])
        body = {
            "external_reference_id": str(request.internal_shipment_id),
            "order_number": str(request.internal_shipment_id),
            "from_address": sendcloud_address(origin),
            "to_address": sendcloud_address(request.destination),
            "ship_with": {"type": "shipping_option_code", "properties": properties},
            "parcels": [self._parcel(request.packages[0])],
            "label_details": {"mime_type": "application/pdf", "dpi": 72},
        }
        journal = self.journal_factory(request.internal_shipment_id, provider)
        fingerprint = hashlib.sha256(
            json.dumps(body, sort_keys=True).encode()
        ).hexdigest()
        if journal.data.get("fingerprint") not in (None, fingerprint):
            raise ShippingProviderError("existing_booking_requires_reconciliation")
        journal.save(fingerprint=fingerprint)
        # Official v3 external_reference_id deduplicates retries, including timeouts.
        _, response = self._call(provider, "POST", "shipments/announce", body)
        data = response.get("data") or {}
        if data.get("id"):
            journal.save(shipment_id=str(data["id"]))
        parcels = data.get("parcels") or []
        if data.get("errors") or len(parcels) != 1:
            raise ShippingProviderError("carrier_announcement_failed")
        parcel = parcels[0]
        if (
            not parcel.get("announced_at")
            or parcel.get("status", {}).get("code") == "ANNOUNCEMENT_FAILED"
        ):
            raise ShippingProviderError("carrier_announcement_failed")
        awb = parcel.get("tracking_number")
        if not data.get("id") or not awb:
            raise ShippingProviderError("invalid_booking_response")
        label = parcel.get("label_file")
        if label:
            try:
                content = base64.b64decode(label, validate=True)
            except (ValueError, binascii.Error):
                raise ShippingProviderError("invalid_label") from None
        else:
            credentials = values(provider, "sendcloud_native")
            auth = base64.b64encode(
                (credentials["public_key"] + ":" + credentials["private_key"]).encode()
            ).decode()
            parcel_id = str(parcel.get("id", ""))
            if not parcel_id.isdigit():
                raise ShippingProviderError("invalid_booking_response")
            content = self.label_transport(
                self.base_url + f"parcels/{parcel_id}/documents/label",
                {"Authorization": "Basic " + auth},
            )
        if not content.startswith(b"%PDF-"):
            raise ShippingProviderError("invalid_label")
        journal.save(tracking_number=awb)
        return ShipmentCreationResult(
            str(data["id"]), awb, status="label_ready", label_content=content
        )

    def cancel_shipment(self, provider, shipment):
        _, response = self._call(
            provider,
            "POST",
            f"shipments/{quote(str(shipment.provider_shipment_id), safe='')}/cancel",
        )
        if response.get("data", {}).get("status") != "cancelled":
            raise ShippingProviderError("cancellation_pending_confirmation")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        _, result = self._call(
            provider,
            "GET",
            "shipments",
            {"shipment_uuids": str(shipment.provider_shipment_id)},
        )
        rows = [
            row
            for row in result.get("data", [])
            if str(row.get("id")) == str(shipment.provider_shipment_id)
        ]
        if len(rows) != 1:
            raise ShippingProviderError("shipment_not_found")
        rows = [
            p
            for p in rows[0].get("parcels", [])
            if p.get("tracking_number") == shipment.tracking_number
        ]
        if len(rows) != 1:
            raise ShippingProviderError("shipment_not_found")
        parcel = rows[0]
        status = self.statuses.get(parcel.get("status", {}).get("code"))
        at = parse_datetime(parcel.get("updated_at", ""))
        if not status or not at:
            raise ShippingProviderError("unmapped_tracking_status")
        if timezone.is_naive(at):
            raise ShippingProviderError("invalid_tracking_timestamp")
        return ShipmentTrackingResult(
            status, at, provider_event_id=f"{parcel['id']}:{parcel['updated_at']}"
        )
