"""Direct Easyship public API 2024-09 rates, labels, cancellation and tracking."""

from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..credentials import payload as credential_payload
from ..services.packages import warehouse_address
from .base import (
    BaseShippingProviderAdapter,
    ShipmentCancellationResult,
    ShipmentCreationResult,
    ShipmentTrackingResult,
    ShippingProviderError,
    ShippingRateResult,
)
from .easypost import address, positive
from .native import BookingJournal, request_json


class NativeEasyshipAdapter(BaseShippingProviderAdapter):
    base_url = "https://public-api.easyship.com/2024-09/"
    states = {
        "info_received": "label_ready",
        "in_transit_to_customer": "in_transit",
        "out_for_delivery": "out_for_delivery",
        "delivered": "delivered",
        "failed_attempt": "delivery_failed",
        "exception": "delivery_failed",
        "lost_by_courier": "delivery_failed",
        "returned_to_shipper": "delivery_failed",
    }

    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_json
        self.journal_factory = journal_factory

    def _call(self, provider, method, path, payload=None):
        token = credential_payload(provider, "easyship_native").strip()
        if not token:
            raise ShippingProviderError("missing_credentials")
        _, result = self.transport(
            method, self.base_url + path, payload, {"Authorization": "Bearer " + token}
        )
        if not isinstance(result, dict) or result.get("error"):
            raise ShippingProviderError("provider_rejected")
        return result

    def check_health(self, provider):
        self._call(provider, "GET", "shipments", {"per_page": 1})
        return True

    @staticmethod
    def _address(value):
        source = address(value)
        if not source["email"] or not source["phone"]:
            raise ShippingProviderError("shipping_contact_email_and_phone_required")
        return {
            "line_1": source["street1"],
            "line_2": source["street2"],
            "city": source["city"],
            "state": source["state"],
            "postal_code": source["zip"],
            "country_alpha2": source["country"],
            "contact_name": source["name"],
            "company_name": value.get("company_name") or source["name"],
            "contact_phone": source["phone"],
            "contact_email": source["email"],
        }

    def _body(self, origin, destination, package, items, currency, reverse=False):
        if not items:
            raise ShippingProviderError("shipment_items_required")
        entries = []
        for item in items:
            quantity = positive(item.get("quantity"))
            if quantity != quantity.to_integral_value() or not item.get("hs_code"):
                raise ShippingProviderError(
                    "item_hs_code_and_integer_quantity_required"
                )
            entries.append(
                {
                    "description": str(item["name"]),
                    "quantity": int(quantity),
                    "hs_code": item["hs_code"],
                    "declared_currency": currency,
                    "declared_customs_value": float(positive(item["unit_price"])),
                    **(
                        {"origin_country_alpha2": item["country_of_origin"]}
                        if item.get("country_of_origin")
                        else {}
                    ),
                }
            )
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        return {
            "origin_address": self._address(origin),
            "destination_address": self._address(destination),
            "return": reverse,
            "parcels": [
                {
                    "total_actual_weight": float(positive(package["weight"])),
                    "box": {
                        key: float(positive(package["dimensions"].get(key)))
                        for key in ("length", "width", "height")
                    },
                    "items": entries,
                }
            ],
            "shipping_settings": {"units": {"weight": "kg", "dimensions": "cm"}},
        }

    @staticmethod
    def _rate(response, currency, code):
        choices = []
        for row in response.get("rates", []):
            if not isinstance(row, dict) or row.get("currency") != currency:
                continue
            service = (row.get("courier_service") or {}).get("id")
            if not service or (code and service != code):
                continue
            try:
                amount = Decimal(str(row["total_charge"]))
                if amount.is_finite() and amount >= 0:
                    choices.append((amount, row))
            except (KeyError, ValueError, InvalidOperation):
                continue
        return min(choices, key=lambda row: row[0]) if choices else None

    def get_rate(self, provider, request):
        if request.cod:
            return ShippingRateResult(
                False,
                currency=request.currency,
                error_code="cod_not_supported_by_adapter",
            )
        origin, destination = warehouse_address(request.warehouse), request.destination
        if request.reverse:
            origin, destination = destination, origin
        payload = self._body(
            origin,
            destination,
            {
                "weight": request.weight,
                "dimensions": {
                    "length": request.length,
                    "width": request.width,
                    "height": request.height,
                },
            },
            request.items,
            request.currency,
            request.reverse,
        )
        selected = self._rate(
            self._call(provider, "POST", "rates", payload),
            request.currency,
            request.service_code,
        )
        return ShippingRateResult(
            bool(selected),
            rate=selected[0] if selected else None,
            currency=request.currency,
            error_code="" if selected else "not_serviceable",
        )

    @staticmethod
    def _result(shipment):
        if not isinstance(shipment, dict) or not shipment.get("easyship_shipment_id"):
            raise ShippingProviderError("invalid_shipment_reference")
        if shipment.get("label_state") not in {
            "generated",
            "printed",
            "shipping_document_generated",
        }:
            raise ShippingProviderError("carrier_label_pending_or_failed")
        trackings = {
            str(row["tracking_number"])
            for row in shipment.get("trackings", [])
            if isinstance(row, dict) and row.get("tracking_number")
        }
        documents = [
            row
            for row in shipment.get("shipping_documents", [])
            if isinstance(row, dict)
            and row.get("category") == "label"
            and isinstance(row.get("url"), str)
            and row["url"].startswith("https://")
        ]
        if len(trackings) != 1 or len(documents) != 1:
            raise ShippingProviderError("carrier_label_requires_reconciliation")
        return ShipmentCreationResult(
            shipment["easyship_shipment_id"],
            trackings.pop(),
            status="label_ready",
            label_url=documents[0]["url"],
        )

    def create_shipment(self, provider, request):
        if request.cod or len(request.packages) != 1:
            raise ShippingProviderError("cod_or_multiple_packages_not_supported")
        journal = self.journal_factory(
            request.internal_shipment_id, provider, request.reverse
        )
        path = "shipments/"
        if (
            not journal.data.get("shipment_id")
            and journal.data.get("phase") == "creating"
        ):
            found = self._call(
                provider,
                "GET",
                "shipments",
                {
                    "platform_order_number": request.internal_shipment_id,
                    "per_page": 100,
                },
            )
            matches = [
                row
                for row in found.get("shipments", [])
                if isinstance(row, dict)
                and (row.get("metadata") or {}).get("animorax_shipment_id")
                == request.internal_shipment_id
            ]
            if len(matches) != 1 or not matches[0].get("easyship_shipment_id"):
                raise ShippingProviderError("booking_requires_reconciliation")
            journal.save(shipment_id=matches[0]["easyship_shipment_id"])
        if not journal.data.get("shipment_id"):
            payload = self._body(
                request.origin or warehouse_address(request.warehouse),
                request.destination,
                request.packages[0],
                request.items,
                request.seller_order.order.currency,
                request.reverse,
            )
            selected = self._rate(
                self._call(provider, "POST", "rates", payload),
                request.seller_order.order.currency,
                request.service_code,
            )
            if not selected:
                raise ShippingProviderError("not_serviceable")
            payload.update(
                metadata={"animorax_shipment_id": request.internal_shipment_id},
                order_data={"platform_order_number": request.internal_shipment_id},
                courier_settings={
                    "courier_service_id": selected[1]["courier_service"]["id"],
                    "allow_fallback": False,
                    "apply_shipping_rules": False,
                },
            )
            payload["shipping_settings"].update(
                buy_label=True,
                buy_label_synchronous=True,
                printing_options={"format": "url", "label": "A4"},
            )
            journal.save(phase="creating")
            response = self._call(provider, "POST", "shipments", payload)
            shipment = response.get("shipment") or {}
            if (
                not isinstance(shipment.get("easyship_shipment_id"), str)
                or not shipment["easyship_shipment_id"]
            ):
                raise ShippingProviderError("booking_requires_reconciliation")
            journal.save(shipment_id=shipment["easyship_shipment_id"], phase="created")
        response = self._call(
            provider, "GET", path + quote(journal.data["shipment_id"], safe="")
        )
        result = self._result(response.get("shipment"))
        journal.save(phase="ready")
        return result

    def cancel_shipment(self, provider, shipment):
        path = "shipments/" + quote(shipment.provider_shipment_id, safe="")
        current = self._call(provider, "GET", path).get("shipment") or {}
        if current.get("shipment_state") == "cancelled":
            return ShipmentCancellationResult("cancelled")
        if current.get("shipment_state") == "cancelling":
            raise ShippingProviderError("cancellation_pending")
        if current.get("label_state") not in {
            "pending",
            "generated",
            "printed",
            "shipping_document_generated",
            "failed",
            "technical_failed",
            "reported",
        } or current.get("delivery_state") not in {
            "not_created",
            "pending",
            "info_received",
            "expired",
        }:
            raise ShippingProviderError("shipment_not_cancellable")
        result = self._call(provider, "POST", path + "/cancel", {})
        if not isinstance(result.get("success"), dict) or not result["success"].get(
            "message"
        ):
            raise ShippingProviderError("cancellation_unconfirmed")
        confirmed = self._call(provider, "GET", path).get("shipment") or {}
        if confirmed.get("shipment_state") != "cancelled":
            raise ShippingProviderError("cancellation_pending")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        result = (
            self._call(
                provider,
                "GET",
                "shipments/" + quote(shipment.provider_shipment_id, safe=""),
            ).get("shipment")
            or {}
        )
        if result.get("easyship_shipment_id") != shipment.provider_shipment_id:
            raise ShippingProviderError("invalid_tracking_reference")
        status = (
            "cancelled"
            if result.get("shipment_state") == "cancelled"
            else self.states.get(result.get("delivery_state"))
        )
        occurred = parse_datetime(str(result.get("updated_at", "")))
        if not status or not occurred or timezone.is_naive(occurred):
            raise ShippingProviderError("unknown_carrier_tracking_status")
        return ShipmentTrackingResult(
            status,
            occurred,
            description="Easyship " + str(result.get("delivery_state", "")),
        )
