"""Direct Delhivery B2C domestic forward API (official One developer portal)."""

import json
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from zoneinfo import ZoneInfo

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
from .carrier_http import request_carrier
from .easypost import positive
from .native import BookingJournal, shipment_currency


class NativeDelhiveryAdapter(BaseShippingProviderAdapter):
    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_carrier
        self.journal_factory = journal_factory

    def _call(self, provider, method, path, payload=None, *, form=False):
        credentials = values(provider, "delhivery_native")
        if not all(
            credentials.get(k) for k in ("api_token", "client_name", "pickup_location")
        ):
            raise ShippingProviderError("missing_credentials")
        host = (
            "staging-express"
            if provider.configuration.get("sandbox") is True
            else "track"
        )
        _, result = self.transport(
            method,
            f"https://{host}.delhivery.com/" + path,
            payload,
            {"Authorization": "Token " + credentials["api_token"]},
            form=form,
        )
        return result

    def check_health(self, provider):
        self._call(provider, "GET", "c/api/pin-codes/json/", {"filter_codes": "110001"})
        return True

    @staticmethod
    def _scope(origin, destination, currency="INR", reverse=False):
        if (
            reverse
            or currency.upper() != "INR"
            or any(
                a.get("country_code", "").upper() != "IN" for a in (origin, destination)
            )
        ):
            raise ShippingProviderError("domestic_inr_forward_only")
        if not all(
            str(a.get("postal_code", "")).isdigit() and len(str(a["postal_code"])) == 6
            for a in (origin, destination)
        ):
            raise ShippingProviderError("invalid_indian_postcode")

    def _serviceable(self, provider, postcode, cod):
        result = self._call(
            provider, "GET", "c/api/pin-codes/json/", {"filter_codes": postcode}
        )
        rows = [r.get("postal_code", {}) for r in result.get("delivery_codes", [])]
        return any(
            str(r.get("pin")) == str(postcode)
            and r.get("pre_paid") == "Y"
            and (not cod or r.get("cod") == "Y")
            and r.get("remarks", "").lower() != "embargo"
            for r in rows
        )

    def get_rate(self, provider, request):
        origin = warehouse_address(request.warehouse)
        self._scope(origin, request.destination, request.currency, request.reverse)
        mode = request.service_code or provider.configuration.get("billing_mode", "S")
        if mode not in {"S", "E"}:
            raise ShippingProviderError("invalid_delhivery_billing_mode")
        if not self._serviceable(
            provider, request.destination["postal_code"], request.cod
        ):
            return ShippingRateResult(
                False, currency="INR", error_code="postcode_not_serviceable"
            )
        query = {
            "md": mode,
            "ss": "Delivered",
            "o_pin": origin["postal_code"],
            "d_pin": request.destination["postal_code"],
            "cgm": str(
                (positive(request.weight) * 1000).to_integral_value(
                    rounding=ROUND_CEILING
                )
            ),
            "pt": "COD" if request.cod else "Pre-paid",
        }
        for field, value in (
            ("l", request.length),
            ("b", request.width),
            ("h", request.height),
        ):
            if value:
                query[field] = str(positive(value))
        result = self._call(
            provider, "GET", "api/kinko/v1/invoice/charges/.json", query
        )
        rows = result if isinstance(result, list) else [result]
        try:
            # This response contains one charge breakdown.
            if len(rows) != 1:
                raise ValueError
            amount = Decimal(str(rows[0]["total_amount"]))
            if not amount.is_finite() or amount < 0:
                raise ValueError
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise ShippingProviderError("invalid_carrier_rate") from None
        return ShippingRateResult(True, amount, "INR", supports_cod=request.cod)

    def create_shipment(self, provider, request):
        origin = request.origin or warehouse_address(request.warehouse)
        self._scope(
            origin,
            request.destination,
            shipment_currency(request),
            request.reverse,
        )
        if len(request.packages) != 1:
            raise ShippingProviderError("single_parcel_required")
        package = request.packages[0]
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        if not self._serviceable(
            provider, request.destination["postal_code"], request.cod
        ):
            raise ShippingProviderError("postcode_not_serviceable")
        credentials = values(provider, "delhivery_native")
        # Pickup is managed in One or by account auto-pickup.
        if provider.configuration.get("pickup_managed_in_one") is not True:
            raise ShippingProviderError("delhivery_pickup_arrangement_required")
        journal = self.journal_factory(request.internal_shipment_id, provider)
        reference = str(request.internal_shipment_id)
        awb = journal.data.get("waybill")
        if journal.data.get("creation_started") and not awb:
            result = self._call(
                provider, "GET", "api/v1/packages/json/", {"ref_ids": reference}
            )
            rows = [r.get("Shipment", {}) for r in result.get("ShipmentData", [])]
            rows = [r for r in rows if str(r.get("ReferenceNo")) == reference]
            if len(rows) != 1 or not rows[0].get("AWB"):
                # An ambiguous POST may already be billed.
                raise ShippingProviderError("existing_booking_requires_reconciliation")
            awb = str(rows[0]["AWB"])
            journal.save(waybill=awb)
        if not awb:
            destination = request.destination
            if not destination.get("mobile_number") or not destination.get(
                "recipient_name"
            ):
                raise ShippingProviderError("recipient_contact_required")
            shipment = {
                "name": destination["recipient_name"],
                "add": " ".join(
                    filter(
                        None,
                        [
                            destination.get("address_line_1"),
                            destination.get("address_line_2"),
                        ],
                    )
                ),
                "pin": destination["postal_code"],
                "city": destination.get("city", ""),
                "state": destination.get("state", ""),
                "country": "India",
                "phone": destination["mobile_number"],
                "order": reference,
                "payment_mode": "COD" if request.cod else "Prepaid",
                "client": credentials["client_name"],
                "total_amount": str(request.declared_value),
                "cod_amount": str(request.declared_value) if request.cod else "0",
                "products_desc": ", ".join(item["name"] for item in request.items),
                "quantity": str(
                    sum(Decimal(str(item["quantity"])) for item in request.items)
                ),
                "weight": str(
                    (positive(package["weight"]) * 1000).to_integral_value(
                        rounding=ROUND_CEILING
                    )
                ),
                "shipping_mode": "Express"
                if (
                    request.service_code
                    or provider.configuration.get("billing_mode", "S")
                )
                == "E"
                else "Surface",
            }
            for target, key in (
                ("shipment_length", "length"),
                ("shipment_width", "width"),
                ("shipment_height", "height"),
            ):
                shipment[target] = str(positive(package.get("dimensions", {}).get(key)))
            journal.save(creation_started=True)
            result = self._call(
                provider,
                "POST",
                "api/cmu/create.json",
                {
                    "format": "json",
                    "data": json.dumps(
                        {
                            "pickup_location": {"name": credentials["pickup_location"]},
                            "shipments": [shipment],
                        }
                    ),
                },
                form=True,
            )
            rows = result.get("packages") or []
            if len(rows) != 1 or not rows[0].get("waybill"):
                raise ShippingProviderError("booking_requires_reconciliation")
            awb = str(rows[0]["waybill"])
            journal.save(waybill=awb)
            if (
                result.get("success") is not True
                or str(rows[0].get("status", "")).lower() != "success"
            ):
                raise ShippingProviderError("provider_rejected")
        label = self._call(
            provider,
            "GET",
            "api/p/packing_slip",
            {"wbns": awb, "pdf": "true", "pdf_size": "4R"},
        )
        rows = label.get("packages") or []
        url = label.get("pdf_download_link") or (
            rows[0].get("pdf_download_link") if len(rows) == 1 else ""
        )
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ShippingProviderError("label_not_ready")
        return ShipmentCreationResult(awb, awb, status="label_ready", label_url=url)

    def cancel_shipment(self, provider, shipment):
        result = self._call(
            provider,
            "POST",
            "api/p/edit",
            {"waybill": shipment.tracking_number, "cancellation": "true"},
        )
        if result.get("status") is not True:
            raise ShippingProviderError("cancellation_not_confirmed")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        result = self._call(
            provider,
            "GET",
            "api/v1/packages/json/",
            {"waybill": shipment.tracking_number},
        )
        rows = [r.get("Shipment", {}) for r in result.get("ShipmentData", [])]
        rows = [r for r in rows if str(r.get("AWB")) == shipment.tracking_number]
        if len(rows) != 1:
            raise ShippingProviderError("shipment_not_found")
        state = rows[0].get("Status", {})
        name, direction = state.get("Status"), state.get("StatusType")
        # Returned-to-origin delivered is not a customer delivery.
        status = (
            "delivery_failed"
            if direction == "RT"
            else {
                "Manifested": "label_ready",
                "In Transit": "in_transit",
                "Dispatched": "out_for_delivery",
                "Delivered": "delivered",
                "Pending": "delivery_failed",
                "Cancelled": "cancelled",
                "Picked Up": "picked_up",
            }.get(name)
        )
        at = parse_datetime(state.get("StatusDateTime", ""))
        if not status or not at:
            raise ShippingProviderError("unmapped_tracking_status")
        if timezone.is_naive(at):
            at = timezone.make_aware(at, ZoneInfo("Asia/Kolkata"))
        return ShipmentTrackingResult(
            status,
            at,
            provider_event_id=f"{shipment.tracking_number}:{at.isoformat()}:{name}",
            location=state.get("StatusLocation", ""),
            description=state.get("Instructions", ""),
        )
