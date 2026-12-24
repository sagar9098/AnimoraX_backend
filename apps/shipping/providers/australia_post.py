"""Direct Australia Post Shipping and Tracking v1 domestic contract parcels."""

import base64
import json
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..credentials import payload as credential_payload
from ..services.packages import warehouse_address
from .base import (
    BaseShippingProviderAdapter,
    ShipmentCreationResult,
    ShipmentTrackingResult,
    ShippingProviderError,
    ShippingRateResult,
)
from .easypost import address, positive
from .native import BookingJournal, request_json


class NativeAustraliaPostAdapter(BaseShippingProviderAdapter):
    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_json
        self.journal_factory = journal_factory

    @staticmethod
    def _credentials(provider):
        try:
            data = json.loads(credential_payload(provider, "australia_post_native"))
            if not isinstance(data, dict) or any(
                not isinstance(data.get(k), str) or not data[k].strip()
                for k in ("api_key", "password", "account_number")
            ):
                raise ValueError
            if (
                not data["account_number"].isdigit()
                or len(data["account_number"]) != 10
            ):
                raise ValueError
            return data
        except (ValueError, TypeError):
            raise ShippingProviderError("invalid_credentials") from None

    def _call(self, provider, method, path, payload=None):
        credentials = self._credentials(provider)
        auth = base64.b64encode(
            (credentials["api_key"] + ":" + credentials["password"]).encode()
        ).decode()
        base = "https://digitalapi.auspost.com.au/"
        if provider.configuration.get("sandbox") is True:
            base += "test/"
        _, response = self.transport(
            method,
            base + "shipping/v1/" + path,
            payload,
            {
                "Authorization": "Basic " + auth,
                "Account-Number": credentials["account_number"],
            },
        )
        if not isinstance(response, dict) or response.get("errors"):
            raise ShippingProviderError("provider_rejected")
        return response

    def _account(self, provider):
        number = self._credentials(provider)["account_number"]
        account = self._call(provider, "GET", "accounts/" + quote(number, safe=""))
        if (
            account.get("account_number") != number
            or account.get("expired") is not False
            or account.get("credit_blocked") is not False
        ):
            raise ShippingProviderError("carrier_account_unavailable")
        return account

    def check_health(self, provider):
        self._account(provider)
        return True

    @staticmethod
    def _address(value):
        item = address(value)
        if item["country"] != "AU":
            raise ShippingProviderError("domestic_australia_only")
        if item["state"] not in {"ACT", "NSW", "NT", "QLD", "SA", "TAS", "VIC", "WA"}:
            raise ShippingProviderError("australian_state_code_required")
        return {
            "name": item["name"],
            "lines": [line for line in (item["street1"], item["street2"]) if line],
            "suburb": item["city"],
            "state": item["state"],
            "postcode": item["zip"],
            "phone": item["phone"],
            "email": item["email"],
        }

    def _body(self, provider, origin, destination, package, code, reference=""):
        product = code or provider.configuration.get("product_id")
        if not isinstance(product, str) or not product.strip():
            raise ShippingProviderError("contract_product_id_required")
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        return {
            "shipment_reference": reference,
            "from": self._address(origin),
            "to": self._address(destination),
            "items": [
                {
                    "product_id": product,
                    "weight": str(positive(package["weight"])),
                    **{
                        key: str(positive(package["dimensions"].get(key)))
                        for key in ("length", "width", "height")
                    },
                    "authority_to_leave": False,
                }
            ],
        }

    def get_rate(self, provider, request):
        if request.currency != "AUD" or request.cod or request.reverse:
            return ShippingRateResult(
                False, currency=request.currency, error_code="aud_domestic_forward_only"
            )
        body = self._body(
            provider,
            warehouse_address(request.warehouse),
            request.destination,
            {
                "weight": request.weight,
                "dimensions": {
                    "length": request.length,
                    "width": request.width,
                    "height": request.height,
                },
            },
            request.service_code,
        )
        response = self._call(
            provider, "POST", "prices/shipments", {"shipments": [body]}
        )
        try:
            shipments = response["shipments"]
            if len(shipments) != 1:
                raise ValueError
            amount = Decimal(str(shipments[0]["shipment_summary"]["total_cost"]))
            if not amount.is_finite() or amount < 0:
                raise ValueError
        except (ValueError, TypeError, KeyError, InvalidOperation):
            raise ShippingProviderError("invalid_carrier_rate") from None
        return ShippingRateResult(True, rate=amount, currency="AUD")

    def create_shipment(self, provider, request):
        if (
            request.seller_order.order.currency != "AUD"
            or request.cod
            or request.reverse
            or len(request.packages) != 1
        ):
            raise ShippingProviderError("aud_single_parcel_domestic_forward_only")
        journal = self.journal_factory(request.internal_shipment_id, provider)
        if not journal.data.get("shipment_id"):
            if journal.data:
                raise ShippingProviderError("booking_requires_reconciliation")
            body = self._body(
                provider,
                request.origin or warehouse_address(request.warehouse),
                request.destination,
                request.packages[0],
                request.service_code,
                request.internal_shipment_id,
            )
            product_id = body["items"][0]["product_id"]
            products = [
                row
                for row in self._account(provider).get("postage_products", [])
                if row.get("product_id") == product_id
                and (row.get("contract") or {}).get("expired") is False
            ]
            if len(products) != 1 or products[0].get("group") not in {
                "Parcel Post",
                "Express Post",
            }:
                raise ShippingProviderError("contract_product_unavailable")
            journal.save(phase="creating", product_group=products[0]["group"])
            result = self._call(
                provider,
                "POST",
                "orders",
                {
                    "order_reference": request.internal_shipment_id,
                    "payment_method": "CHARGE_TO_ACCOUNT",
                    "shipments": [body],
                },
            )
            order = result.get("order") or {}
            rows = order.get("shipments") or []
            if (
                not order.get("order_id")
                or len(rows) != 1
                or not rows[0].get("shipment_id")
            ):
                raise ShippingProviderError("booking_requires_reconciliation")
            items = rows[0].get("items") or []
            tracking = (
                (items[0].get("tracking_details") or {}).get("article_id")
                if len(items) == 1
                else None
            )
            if not isinstance(tracking, str) or not tracking.strip():
                # Save known external references even if the carrier omitted tracking.
                journal.save(
                    order_id=order["order_id"], shipment_id=rows[0]["shipment_id"]
                )
                raise ShippingProviderError("tracking_requires_reconciliation")
            journal.save(
                order_id=order["order_id"],
                shipment_id=rows[0]["shipment_id"],
                awb=tracking,
                phase="manifested",
            )
        if not journal.data.get("awb"):
            raise ShippingProviderError("tracking_requires_reconciliation")
        if journal.data.get("label_request_id"):
            response = self._call(
                provider,
                "GET",
                "labels/" + quote(journal.data["label_request_id"], safe=""),
            )
        else:
            response = self._call(
                provider,
                "POST",
                "labels",
                {
                    "wait_for_label_url": True,
                    "shipments": [{"shipment_id": journal.data["shipment_id"]}],
                    "preferences": [
                        {
                            "type": "PRINT",
                            "format": "PDF",
                            "groups": [
                                {
                                    "group": journal.data["product_group"],
                                    "layout": "A4-1pp",
                                    "branded": True,
                                    "left_offset": 0,
                                    "top_offset": 0,
                                }
                            ],
                        }
                    ],
                },
            )
        labels = response.get("labels") or []
        if len(labels) != 1:
            raise ShippingProviderError("carrier_label_pending")
        label = labels[0]
        if label.get("request_id"):
            journal.save(label_request_id=label["request_id"])
        if (
            label.get("status") != "AVAILABLE"
            or not isinstance(label.get("url"), str)
            or not label["url"].startswith("https://")
        ):
            raise ShippingProviderError("carrier_label_pending")
        journal.save(phase="ready")
        return ShipmentCreationResult(
            journal.data["shipment_id"],
            journal.data["awb"],
            status="label_ready",
            label_url=label["url"],
        )

    def cancel_shipment(self, provider, shipment):
        # POST /orders manifests shipments. DELETE /shipments only deletes
        # unmanifested shipments and must not be substituted for postage refund.
        raise ShippingProviderError("manifested_shipment_void_requires_carrier_support")

    def track_shipment(self, provider, shipment):
        response = self._call(
            provider, "GET", "track", {"tracking_ids": shipment.tracking_number}
        )
        matches = [
            row
            for row in response.get("tracking_results", [])
            if row.get("tracking_id") == shipment.tracking_number
            and not row.get("errors")
        ]
        if len(matches) != 1:
            raise ShippingProviderError("invalid_tracking_reference")
        items = [
            row
            for row in matches[0].get("trackable_items", [])
            if row.get("article_id") == shipment.tracking_number
        ]
        if len(items) != 1:
            raise ShippingProviderError("invalid_tracking_reference")
        states = {
            "Delivered": "delivered",
            "In Transit": "in_transit",
            "Pending": "label_ready",
            "Attempted Delivery": "delivery_failed",
            "Awaiting Collection": "delivery_failed",
        }
        state = states.get(items[0].get("status"))
        events = []
        for event in items[0].get("events", []):
            occurred = parse_datetime(str(event.get("date", "")))
            if occurred and timezone.is_aware(occurred):
                events.append((occurred, event))
        if not events or not state:
            raise ShippingProviderError("unknown_carrier_tracking_status")
        occurred, event = max(events, key=lambda row: row[0])
        if event.get("description") == "With Australia Post for delivery today":
            state = "out_for_delivery"
        return ShipmentTrackingResult(
            state,
            occurred,
            location=str(event.get("location", "")),
            description=str(event.get("description", "")),
        )
