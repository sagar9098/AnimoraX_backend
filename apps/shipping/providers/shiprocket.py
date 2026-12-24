"""Native Shiprocket domestic forward fulfilment using the external v1 API."""

import hashlib
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.utils import timezone

from ..credentials import payload as credential_payload
from .base import (
    BaseShippingProviderAdapter,
    ShipmentCancellationResult,
    ShipmentCreationResult,
    ShipmentTrackingResult,
    ShippingProviderError,
    ShippingRateResult,
    ShippingRequest,
)
from .native import BookingJournal, request_json


class NativeShiprocketAdapter(BaseShippingProviderAdapter):
    base_url = "https://apiv2.shiprocket.in/v1/external/"
    tracking_statuses = {
        1: "label_ready",
        2: "label_ready",
        3: "label_ready",
        4: "label_ready",
        5: "label_ready",
        6: "picked_up",
        7: "delivered",
        8: "cancelled",
        9: "delivery_failed",
        10: "delivery_failed",
        12: "delivery_failed",
        17: "out_for_delivery",
        18: "in_transit",
        21: "delivery_failed",
        22: "in_transit",
        24: "delivery_failed",
        25: "delivery_failed",
        38: "in_transit",
        39: "in_transit",
        42: "picked_up",
        45: "cancelled",
    }

    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_json
        self.journal_factory = journal_factory

    def _credentials(self, provider):
        try:
            raw = credential_payload(provider, "shiprocket_native")
            values = json.loads(raw)
            if not all(
                isinstance(values.get(key), str) and values[key].strip()
                for key in ("email", "password", "pickup_location")
            ):
                raise ValueError
            return values
        except (KeyError, TypeError, ValueError):
            raise ShippingProviderError("missing_shiprocket_credentials") from None

    def _call(self, provider, method, path, payload=None):
        credentials = self._credentials(provider)
        cache_key = (
            "shiprocket-token-"
            + hashlib.sha256(
                json.dumps(credentials, sort_keys=True).encode()
            ).hexdigest()
        )
        token = cache.get(cache_key)
        if not token:
            _, result = self.transport(
                "POST",
                self.base_url + "auth/login",
                {"email": credentials["email"], "password": credentials["password"]},
            )
            token = result.get("token")
            if not isinstance(token, str) or not token:
                raise ShippingProviderError("authentication_failed")
            cache.set(cache_key, token, 8 * 24 * 3600)
        try:
            return self.transport(
                method,
                self.base_url + path,
                payload,
                {"Authorization": f"Bearer {token}"},
            )
        except ShippingProviderError as error:
            if error.code == "http_401":
                cache.delete(cache_key)
            raise

    def check_health(self, provider):
        self._pickup(provider)
        return True

    def _pickup(self, provider, warehouse=None):
        _, response = self._call(provider, "GET", "settings/company/pickup")
        name = self._credentials(provider)["pickup_location"]
        rows = response.get("data", {}).get("shipping_address", [])
        matches = [row for row in rows if row.get("pickup_location") == name]
        if len(matches) != 1:
            raise ShippingProviderError("registered_pickup_location_required")
        if warehouse and str(matches[0].get("pin_code")) != str(warehouse.postal_code):
            raise ShippingProviderError("pickup_warehouse_postcode_mismatch")
        return matches[0]

    def _courier(self, provider, request):
        if (
            request.reverse
            or request.currency.upper() != "INR"
            or request.destination.get("country_code", "IN").upper() != "IN"
            or request.warehouse.country_code.upper() != "IN"
        ):
            raise ShippingProviderError("native_shiprocket_domestic_forward_only")
        self._pickup(provider, request.warehouse)
        _, response = self._call(
            provider,
            "GET",
            "courier/serviceability/",
            {
                "pickup_postcode": request.warehouse.postal_code,
                "delivery_postcode": request.destination["postal_code"],
                "cod": int(request.cod),
                "weight": str(request.weight),
            },
        )
        rows = response.get("data", {}).get("available_courier_companies", [])
        candidates = []
        for row in rows:
            if (
                request.service_code
                and str(row.get("courier_company_id")) != request.service_code
            ):
                continue
            if request.cod and str(row.get("cod")) != "1":
                continue
            try:
                rate = Decimal(str(row["rate"]))
                if (
                    not rate.is_finite()
                    or rate < 0
                    or not str(row["courier_company_id"]).isdigit()
                ):
                    raise ValueError
            except (KeyError, ValueError, TypeError, InvalidOperation):
                continue
            candidates.append((rate, row))
        return min(candidates, key=lambda item: item[0]) if candidates else None

    def get_rate(self, provider, request):
        selected = self._courier(provider, request)
        if not selected:
            return ShippingRateResult(False, error_code="not_serviceable")
        rate, row = selected
        days = str(row.get("estimated_delivery_days", ""))
        return ShippingRateResult(
            True,
            rate=rate,
            currency="INR",
            estimated_days=int(days) if days.isdigit() else None,
            supports_cod=str(row.get("cod")) == "1",
        )

    def _payload(self, provider, request):
        if (
            request.reverse
            or request.warehouse.country_code.upper() != "IN"
            or request.destination.get("country_code", "").upper() != "IN"
        ):
            raise ShippingProviderError("native_shiprocket_domestic_forward_only")
        if not request.packages or len(request.packages) != 1:
            raise ShippingProviderError("one_package_required")
        package = request.packages[0]
        dimensions = package.get("dimensions", {})
        try:
            size = {
                key: Decimal(str(dimensions[key]))
                for key in ("length", "width", "height")
            }
            weight = Decimal(str(package["weight"]))
            if any(
                not value.is_finite() or value <= 0
                for value in [*size.values(), weight]
            ):
                raise ValueError
            items = []
            for item in request.items:
                quantity = Decimal(str(item["quantity"]))
                if quantity <= 0 or quantity != quantity.to_integral_value():
                    raise ValueError
                items.append(
                    {
                        "name": item["name"],
                        "sku": item["sku"],
                        "units": int(quantity),
                        "selling_price": str(item["unit_price"]),
                        "hsn": item.get("hs_code", ""),
                    }
                )
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise ShippingProviderError("invalid_shiprocket_package") from None
        address = request.destination
        names = str(address.get("recipient_name", "")).strip().split(maxsplit=1)
        required = ("address_line_1", "city", "state", "postal_code", "mobile_number")
        if not names or any(not address.get(key) for key in required) or not items:
            raise ShippingProviderError("complete_delivery_address_required")
        return {
            "order_id": request.internal_shipment_id,
            "order_date": request.seller_order.created_at.strftime("%Y-%m-%d %H:%M"),
            "pickup_location": self._credentials(provider)["pickup_location"],
            "billing_customer_name": names[0],
            "billing_last_name": names[1] if len(names) > 1 else "",
            "billing_address": address["address_line_1"],
            "billing_address_2": address.get("address_line_2", ""),
            "billing_city": address["city"],
            "billing_pincode": address["postal_code"],
            "billing_state": address["state"],
            "billing_country": "India",
            "billing_email": address.get("email", ""),
            "billing_phone": address["mobile_number"],
            "shipping_is_billing": True,
            "order_items": items,
            "payment_method": "COD" if request.cod else "Prepaid",
            "sub_total": str(request.declared_value),
            "length": str(size["length"]),
            "breadth": str(size["width"]),
            "height": str(size["height"]),
            "weight": str(weight),
        }

    def create_shipment(self, provider, request):
        payload = self._payload(provider, request)
        journal = self.journal_factory(request.internal_shipment_id, provider)
        if not journal.data.get("courier_id"):
            package = request.packages[0]
            selected = self._courier(
                provider,
                ShippingRequest(
                    warehouse=request.warehouse,
                    destination=request.destination,
                    weight=Decimal(str(package["weight"])),
                    cod=request.cod,
                    service_code=request.service_code,
                ),
            )
            if selected is None:
                raise ShippingProviderError("not_serviceable")
            journal.save(courier_id=selected[1]["courier_company_id"])
        if journal.data.get("phase") == "creating" and not journal.data.get(
            "shipment_id"
        ):
            # An interrupted POST may have booked successfully; reconcile it first.
            _, existing = self._call(
                provider, "GET", "orders", {"search": request.internal_shipment_id}
            )
            matches = [
                row
                for row in existing.get("data", [])
                if str(row.get("channel_order_id")) == request.internal_shipment_id
            ]
            if len(matches) != 1 or not matches[0].get("shipments"):
                raise ShippingProviderError("booking_requires_reconciliation")
            row = matches[0]
            journal.save(
                order_id=row["id"],
                shipment_id=row["shipments"][0]["id"],
                phase="created",
            )
        if not journal.data.get("shipment_id"):
            journal.save(phase="creating")
            _, result = self._call(provider, "POST", "orders/create/adhoc", payload)
            if not result.get("order_id") or not result.get("shipment_id"):
                raise ShippingProviderError("booking_requires_reconciliation")
            journal.save(
                order_id=result["order_id"],
                shipment_id=result["shipment_id"],
                phase="created",
            )
        shipment_id = journal.data["shipment_id"]
        if not journal.data.get("awb"):
            # Check existing AWB first when resuming after a network interruption.
            _, existing = self._call(
                provider, "GET", f"shipments/{quote(str(shipment_id), safe='')}"
            )
            awb = existing.get("data", {}).get("awb", "")
            if not awb:
                assignment = {
                    "shipment_id": shipment_id,
                    "courier_id": journal.data["courier_id"],
                }
                _, result = self._call(
                    provider, "POST", "courier/assign/awb", assignment
                )
                awb = result.get("response", {}).get("data", {}).get("awb_code")
                if result.get("awb_assign_status") != 1 or not awb:
                    raise ShippingProviderError("awb_assignment_failed")
            journal.save(awb=str(awb), phase="awb_assigned")
        if not journal.data.get("label_url"):
            _, label = self._call(
                provider,
                "POST",
                "courier/generate/label",
                {"shipment_id": [shipment_id]},
            )
            if label.get("label_created") != 1 or not str(
                label.get("label_url", "")
            ).startswith("https://"):
                raise ShippingProviderError("label_generation_failed")
            journal.save(label_url=label["label_url"], phase="label_ready")
        if not journal.data.get("pickup_requested"):
            _, pickup = self._call(
                provider,
                "POST",
                "courier/generate/pickup",
                {"shipment_id": [shipment_id]},
            )
            if pickup.get("pickup_status") != 1:
                raise ShippingProviderError("pickup_request_unconfirmed")
            journal.save(pickup_requested=True, phase="ready")
        return ShipmentCreationResult(
            str(shipment_id),
            journal.data["awb"],
            status="label_ready",
            label_url=journal.data["label_url"],
        )

    def cancel_shipment(self, provider, shipment):
        booking = shipment.provider_snapshot.get("native_booking", {})
        order_id = booking.get("order_id")
        if not order_id:
            raise ShippingProviderError("provider_order_reference_missing")
        status, _ = self._call(provider, "POST", "orders/cancel", {"ids": [order_id]})
        if status != 204:
            raise ShippingProviderError("cancellation_requires_confirmation")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        _, response = self._call(
            provider,
            "GET",
            "courier/track/awb/" + quote(shipment.tracking_number, safe=""),
        )
        data = response.get("tracking_data", {})
        code = data.get("shipment_status")
        statuses = self.tracking_statuses
        if code not in statuses:
            raise ShippingProviderError("unknown_carrier_tracking_status")
        return ShipmentTrackingResult(
            statuses[code],
            timezone.now(),
            description="Shiprocket tracking status " + str(code),
        )

    @classmethod
    def normalize_webhook(cls, payload):
        if not isinstance(payload, dict):
            raise ShippingProviderError("invalid_tracking_payload")
        awb = payload.get("awb")
        if not isinstance(awb, str) or not awb.strip():
            raise ShippingProviderError("invalid_tracking_reference")
        try:
            code = int(payload["shipment_status_id"])
        except (KeyError, ValueError, TypeError):
            raise ShippingProviderError("invalid_tracking_status") from None
        entity = {"tracking_number": awb}
        if code not in cls.tracking_statuses:
            return {"event": "tracking.unmapped", "shipment": entity}
        try:
            occurred = datetime.fromisoformat(payload["current_timestamp"])
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
        except (KeyError, TypeError, ValueError):
            raise ShippingProviderError("invalid_tracking_timestamp") from None
        entity.update(
            status=cls.tracking_statuses[code],
            occurred_at=occurred.isoformat(),
            description=str(payload.get("current_status", "")),
        )
        return {"event": "tracking.updated", "shipment": entity}
