"""Direct EasyPost v2 shipments, postage purchase, tracking and postage refunds."""

import base64
import hashlib
import hmac
import json
from decimal import ROUND_UP, Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from urllib.parse import quote

from django.core.cache import cache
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
from .native import BookingJournal, request_json


def positive(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number <= 0:
            raise ValueError
        return number
    except (ValueError, TypeError, InvalidOperation):
        raise ShippingProviderError("invalid_package_value") from None


def address(value):
    required = (
        "recipient_name",
        "address_line_1",
        "city",
        "postal_code",
        "country_code",
    )
    if any(not str(value.get(key, "")).strip() for key in required):
        raise ShippingProviderError("complete_shipping_address_required")
    return {
        "name": value["recipient_name"],
        "street1": value["address_line_1"],
        "street2": value.get("address_line_2", ""),
        "city": value["city"],
        "state": value.get("state", ""),
        "zip": value["postal_code"],
        "country": value["country_code"].upper(),
        "phone": value.get("mobile_number", ""),
        "email": value.get("email", ""),
    }


class NativeEasyPostAdapter(BaseShippingProviderAdapter):
    base_url = "https://api.easypost.com/v2/"
    tracking_statuses = {
        "pre_transit": "label_ready",
        "in_transit": "in_transit",
        "out_for_delivery": "out_for_delivery",
        "delivered": "delivered",
        "failure": "delivery_failed",
        "error": "delivery_failed",
        "return_to_sender": "delivery_failed",
        "cancelled": "cancelled",
    }

    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_json
        self.journal_factory = journal_factory

    def _key(self, provider):
        key = credential_payload(provider, "easypost_native").strip()
        if not key:
            raise ShippingProviderError("missing_credentials")
        return key

    def _call(self, provider, method, path, payload=None):
        header = base64.b64encode((self._key(provider) + ":").encode()).decode()
        _, response = self.transport(
            method, self.base_url + path, payload, {"Authorization": "Basic " + header}
        )
        if not isinstance(response, dict) or response.get("error"):
            raise ShippingProviderError("provider_rejected")
        return response

    def check_health(self, provider):
        self._call(provider, "GET", "carrier_accounts")
        return True

    def _body(
        self,
        provider,
        *,
        origin,
        destination,
        package,
        reference="",
        reverse=False,
        customs=None,
    ):
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        dimensions = package.get("dimensions", {})
        parcel = {
            key: str(
                (positive(dimensions.get(key)) / Decimal("2.54")).quantize(
                    Decimal("0.1"), rounding=ROUND_UP
                )
            )
            for key in ("length", "width", "height")
        }
        parcel["weight"] = str(
            positive(package.get("weight")) * Decimal("35.2739619496")
        )
        body = {
            "from_address": address(origin),
            "to_address": address(destination),
            "parcel": parcel,
            "reference": reference,
            "is_return": reverse,
            "options": {"label_format": "PDF"},
        }
        accounts = provider.configuration.get("carrier_accounts")
        if accounts:
            if not isinstance(accounts, list) or not all(
                isinstance(item, str) and item.startswith("ca_") for item in accounts
            ):
                raise ShippingProviderError("invalid_carrier_accounts")
            body["carrier_accounts"] = accounts
        if origin["country_code"].upper() != destination["country_code"].upper():
            signer = provider.configuration.get("customs_signer", "")
            if (
                not signer
                or provider.configuration.get("customs_certify") is not True
                or not customs
                or not customs.get("items")
            ):
                raise ShippingProviderError("customs_declaration_required")
            entries = []
            for item in customs["items"]:
                quantity = positive(item.get("quantity"))
                if not item.get("hs_code") or not item.get("country_of_origin"):
                    raise ShippingProviderError("invalid_customs_item")
                entries.append(
                    {
                        "description": item["name"],
                        "quantity": str(quantity),
                        "weight": str(
                            positive(item["weight"])
                            * Decimal("35.2739619496")
                            * quantity
                        ),
                        "value": str(positive(item["unit_price"]) * quantity),
                        "currency": customs["currency"],
                        "hs_tariff_number": item["hs_code"],
                        "origin_country": item["country_of_origin"],
                    }
                )
            body["customs_info"] = {
                "customs_certify": True,
                "customs_signer": signer,
                "contents_type": "merchandise",
                "restriction_type": "none",
                "non_delivery_option": "return",
                "customs_items": entries,
            }
        return {"shipment": body}

    def _rate(self, response, currency, service_code, return_services=None):
        matches = []
        for row in response.get("rates", []):
            if (
                return_services is not None
                and f"{row.get('carrier')}:{row.get('service')}" not in return_services
            ):
                continue
            if str(row.get("currency", "")).upper() != currency.upper():
                continue
            if service_code and row.get("service") != service_code:
                continue
            try:
                value = Decimal(str(row["rate"]))
                if (
                    not value.is_finite()
                    or value < 0
                    or not str(row["id"]).startswith("rate_")
                ):
                    continue
            except (KeyError, ValueError, InvalidOperation):
                continue
            matches.append((value, row))
        return min(matches, key=lambda item: item[0]) if matches else None

    def get_rate(self, provider, request):
        if request.cod:
            return ShippingRateResult(
                False,
                currency=request.currency,
                error_code="cod_not_supported_by_adapter",
            )
        origin, destination = warehouse_address(request.warehouse), request.destination
        from ..services.packages import customs_for_items

        customs = customs_for_items(
            request.items, origin, destination, request.currency
        )
        payload = self._body(
            provider,
            origin=origin,
            destination=destination,
            package={
                "weight": str(request.weight),
                "dimensions": {
                    "length": request.length,
                    "width": request.width,
                    "height": request.height,
                },
            },
            reverse=request.reverse,
            customs=customs,
        )
        key = (
            "ep-rates-"
            + hashlib.sha256(
                (
                    self._key(provider)
                    + json.dumps(payload, sort_keys=True, default=str)
                ).encode()
            ).hexdigest()
        )
        response = cache.get(key)
        if response is None:
            response = self._call(provider, "POST", "shipments", payload)
            cache.set(key, response, 60)
        selected = self._rate(
            response,
            request.currency,
            request.service_code,
            provider.configuration.get("return_services", [])
            if request.reverse
            else None,
        )
        if selected is None:
            return ShippingRateResult(
                False, currency=request.currency, error_code="not_serviceable"
            )
        amount, rate = selected
        days = rate.get("delivery_days")
        return ShippingRateResult(
            True,
            rate=amount,
            currency=request.currency,
            estimated_days=days if isinstance(days, int) and days >= 0 else None,
            supports_cod=False,
        )

    def create_shipment(self, provider, request):
        if request.cod:
            raise ShippingProviderError("cod_not_supported_by_adapter")
        if len(request.packages) != 1:
            raise ShippingProviderError("one_package_required")
        origin = request.origin or warehouse_address(request.warehouse)
        destination = request.destination
        if request.reverse:
            origin, destination = destination, origin
        payload = self._body(
            provider,
            origin=origin,
            destination=destination,
            package=request.packages[0],
            reference=request.internal_shipment_id,
            reverse=request.reverse,
            customs=request.customs,
        )
        journal = self.journal_factory(
            request.internal_shipment_id, provider, request.reverse
        )
        if not journal.data.get("shipment_id"):
            # Creating an unpurchased rating shipment has no postage charge.
            response = self._call(provider, "POST", "shipments", payload)
            shipment_id = response.get("id", "")
            if not isinstance(shipment_id, str) or not shipment_id.startswith("shp_"):
                raise ShippingProviderError("invalid_shipment_reference")
            journal.save(shipment_id=shipment_id, phase="rated")
        shipment_id = journal.data["shipment_id"]
        response = self._call(
            provider, "GET", "shipments/" + quote(shipment_id, safe="")
        )
        if not response.get("tracking_code"):
            if journal.data.get("phase") == "purchasing":
                raise ShippingProviderError("postage_purchase_requires_reconciliation")
            selected = self._rate(
                response,
                request.seller_order.order.currency,
                request.service_code,
                provider.configuration.get("return_services", [])
                if request.reverse
                else None,
            )
            if selected is None:
                raise ShippingProviderError("not_serviceable")
            journal.save(phase="purchasing", rate_id=selected[1]["id"])
            response = self._call(
                provider,
                "POST",
                f"shipments/{quote(shipment_id, safe='')}/buy",
                {"rate": {"id": selected[1]["id"]}},
            )
        label = response.get("postage_label", {}).get("label_pdf_url") or response.get(
            "postage_label", {}
        ).get("label_url")
        tracking = response.get("tracking_code")
        if (
            not tracking
            or not isinstance(label, str)
            or not label.startswith("https://")
        ):
            raise ShippingProviderError("postage_purchase_requires_reconciliation")
        journal.save(phase="ready", awb=str(tracking), label_url=label)
        return ShipmentCreationResult(
            shipment_id, str(tracking), status="label_ready", label_url=label
        )

    def cancel_shipment(self, provider, shipment):
        path = "shipments/" + quote(shipment.provider_shipment_id, safe="")
        response = self._call(provider, "GET", path)
        status = response.get("refund_status")
        if status == "refunded":
            return ShipmentCancellationResult("cancelled")
        if status == "submitted":
            raise ShippingProviderError("postage_refund_pending")
        if status in {"rejected", "not_applicable"}:
            raise ShippingProviderError("postage_refund_rejected")
        response = self._call(provider, "POST", path + "/refund", {})
        if response.get("refund_status") != "refunded":
            raise ShippingProviderError("postage_refund_pending")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        response = self._call(
            provider,
            "GET",
            "shipments/" + quote(shipment.provider_shipment_id, safe=""),
        )
        statuses = self.tracking_statuses
        if response.get("refund_status") == "refunded":
            return ShipmentTrackingResult(
                "cancelled",
                timezone.now(),
                description="Carrier postage refund confirmed",
            )
        if response.get("status") not in statuses:
            raise ShippingProviderError("unknown_carrier_tracking_status")
        return ShipmentTrackingResult(
            statuses[response["status"]],
            timezone.now(),
            description="EasyPost " + response["status"],
        )

    @staticmethod
    def verify_webhook(secret, raw_body, headers, path):
        try:
            timestamp = headers["X-Timestamp"]
            signed_path = headers["X-Path"]
            provided = headers["X-Hmac-Signature-V2"]
            sent = parsedate_to_datetime(timestamp)
            if sent.tzinfo is None:
                from datetime import UTC

                sent = sent.replace(tzinfo=UTC)
            age = (timezone.now() - sent).total_seconds()
            if not path or signed_path != path or not -30 <= age <= 60:
                raise ValueError
            message = (timestamp + "POST" + signed_path).encode() + raw_body
            expected = (
                "hmac-sha256-hex="
                + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
            )
            if not hmac.compare_digest(expected.encode(), provided.lower().encode()):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ShippingProviderError("invalid_webhook_signature") from None

    @classmethod
    def normalize_webhook(cls, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
            raise ShippingProviderError("invalid_tracking_payload")
        result = payload["result"]
        awb = result.get("tracking_code")
        if not isinstance(awb, str) or not awb.strip():
            raise ShippingProviderError("invalid_tracking_reference")
        entity = {"tracking_number": awb}
        if (
            payload.get("description") != "tracker.updated"
            or result.get("status") not in cls.tracking_statuses
        ):
            return {"event": "tracking.unmapped", "shipment": entity}
        occurred_at = result.get("updated_at") or payload.get("created_at")
        if not isinstance(occurred_at, str) or parse_datetime(occurred_at) is None:
            raise ShippingProviderError("invalid_tracking_timestamp")
        entity.update(
            status=cls.tracking_statuses[result["status"]],
            occurred_at=occurred_at,
            description="EasyPost " + result["status"],
        )
        return {"event": "tracking.updated", "shipment": entity}
