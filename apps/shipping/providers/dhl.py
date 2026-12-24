"""MyDHL Express REST 3.4.1; never substitute pickup cancellation for a void."""

import base64
import json
from datetime import timedelta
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


class NativeDHLExpressAdapter(BaseShippingProviderAdapter):
    """Account-priced parcels; unsupported contract operations fail explicitly."""

    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_json
        self.journal_factory = journal_factory

    def _credentials(self, provider):
        try:
            credentials = json.loads(credential_payload(provider, "dhl_express_native"))
            if not isinstance(credentials, dict) or any(
                not isinstance(credentials.get(key), str)
                or not credentials[key].strip()
                for key in ("username", "password", "account_number")
            ):
                raise ValueError
            return credentials
        except (ValueError, TypeError):
            raise ShippingProviderError("invalid_credentials") from None

    def _call(self, provider, method, path, payload=None):
        credentials = self._credentials(provider)
        auth = base64.b64encode(
            (credentials["username"] + ":" + credentials["password"]).encode()
        ).decode()
        base = "https://express.api.dhl.com/mydhlapi/"
        if provider.configuration.get("sandbox") is True:
            base += "test/"
        status, result = self.transport(
            method,
            base + path,
            payload,
            {"Authorization": "Basic " + auth, "x-version": "3.4.1"},
        )
        if not isinstance(result, dict) or result.get("detail") or status >= 400:
            raise ShippingProviderError("provider_rejected")
        return result

    @staticmethod
    def _postal(value):
        source = address(value)
        result = {
            "postalCode": source["zip"],
            "cityName": source["city"],
            "countryCode": source["country"],
            "addressLine1": source["street1"],
        }
        if source["street2"]:
            result["addressLine2"] = source["street2"]
        return result

    @classmethod
    def _party(cls, value):
        if not str(value.get("mobile_number", "")).strip():
            raise ShippingProviderError("shipping_contact_phone_required")
        contact = {
            "phone": value["mobile_number"],
            "fullName": value["recipient_name"],
            "companyName": value.get("company_name") or value["recipient_name"],
        }
        if value.get("email"):
            contact["email"] = value["email"]
        return {"postalAddress": cls._postal(value), "contactInformation": contact}

    @staticmethod
    def _packages(packages):
        if not packages:
            raise ShippingProviderError("package_required")
        return [
            {
                "weight": float(positive(package.get("weight"))),
                "dimensions": {
                    key: float(positive((package.get("dimensions") or {}).get(key)))
                    for key in ("length", "width", "height")
                },
            }
            for package in packages
        ]

    @staticmethod
    def _planned():
        # UTC is explicit; carrier validates local cutoffs and working days.
        return (timezone.now() + timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M:%S GMT+00:00"
        )

    def _rate_body(self, provider, origin, destination, packages, currency, value):
        international = (
            origin["country_code"].upper() != destination["country_code"].upper()
        )
        return {
            "customerDetails": {
                "shipperDetails": self._postal(origin),
                "receiverDetails": self._postal(destination),
            },
            "accounts": [
                {
                    "typeCode": "shipper",
                    "number": self._credentials(provider)["account_number"],
                }
            ],
            "plannedShippingDateAndTime": self._planned(),
            "unitOfMeasurement": "metric",
            "isCustomsDeclarable": international,
            "monetaryAmount": [
                {
                    "typeCode": "declaredValue",
                    "value": float(value),
                    "currency": currency,
                }
            ],
            "nextBusinessDay": True,
            "packages": self._packages(packages),
        }

    @staticmethod
    def _product(response, currency, code):
        choices = []
        for product in response.get("products", []):
            if not isinstance(product, dict) or not product.get("productCode"):
                continue
            if code and product["productCode"] != code:
                continue
            for price in product.get("totalPrice", []):
                if (
                    price.get("priceCurrency") != currency
                    or price.get("currencyType") != "BILLC"
                ):
                    continue
                try:
                    amount = Decimal(str(price["price"]))
                    if amount.is_finite() and amount >= 0:
                        choices.append((amount, product))
                except (ValueError, KeyError, InvalidOperation):
                    continue
        return min(choices, key=lambda row: row[0]) if choices else None

    def check_health(self, provider):
        self._call(provider, "GET", "reference-data", {"datasetName": "productCode"})
        return True

    @staticmethod
    def _declaration(request):
        customs = request.customs or {}
        items = customs.get("items") or []
        if not items or customs.get("incoterm") not in {"DAP", "DDP"}:
            raise ShippingProviderError("customs_information_required")
        lines = []
        for index, item in enumerate(items, 1):
            quantity = positive(item.get("quantity"))
            if (
                quantity != quantity.to_integral_value()
                or not item.get("hs_code")
                or not item.get("country_of_origin")
            ):
                raise ShippingProviderError("customs_information_required")
            weight = positive(item.get("weight")) * quantity
            lines.append(
                {
                    "number": index,
                    "description": str(item.get("name", "")),
                    "price": float(positive(item.get("unit_price"))),
                    "quantity": {"value": int(quantity), "unitOfMeasurement": "PCS"},
                    "manufacturerCountry": item["country_of_origin"],
                    "commodityCodes": [
                        {"typeCode": "outbound", "value": item["hs_code"]}
                    ],
                    "weight": {"netValue": float(weight)},
                    "exportReasonType": "commercial_purpose_or_sale",
                }
            )
        return {
            "lineItems": lines,
            "incoterm": customs["incoterm"],
            "invoice": {
                "number": str(request.seller_order.seller_order_number),
                "date": request.seller_order.created_at.date().isoformat(),
            },
        }

    def get_rate(self, provider, request):
        if request.cod:
            return ShippingRateResult(
                False,
                currency=request.currency,
                error_code="cod_not_supported_by_adapter",
            )
        if request.reverse:
            return ShippingRateResult(
                False,
                currency=request.currency,
                error_code="reverse_not_supported_by_adapter",
            )
        body = self._rate_body(
            provider,
            warehouse_address(request.warehouse),
            request.destination,
            (
                {
                    "weight": request.weight,
                    "dimensions": {
                        "length": request.length,
                        "width": request.width,
                        "height": request.height,
                    },
                },
            ),
            request.currency,
            request.declared_value,
        )
        selected = self._product(
            self._call(provider, "POST", "rates", body),
            request.currency,
            request.service_code or provider.configuration.get("product_code", ""),
        )
        return ShippingRateResult(
            bool(selected),
            rate=selected[0] if selected else None,
            currency=request.currency,
            error_code="" if selected else "not_serviceable",
        )

    def create_shipment(self, provider, request):
        if request.cod or request.reverse:
            raise ShippingProviderError("cod_or_reverse_not_supported_by_adapter")
        journal = self.journal_factory(request.internal_shipment_id, provider)
        if journal.data:
            # Message-Reference is correlation, not a documented idempotency key.
            # Never repeat a shipment creation after an uncertain response.
            raise ShippingProviderError("existing_booking_requires_reconciliation")
        origin = request.origin or warehouse_address(request.warehouse)
        currency = request.seller_order.order.currency
        rates = self._rate_body(
            provider,
            origin,
            request.destination,
            request.packages,
            currency,
            request.declared_value,
        )
        selected = self._product(
            self._call(provider, "POST", "rates", rates),
            currency,
            request.service_code or provider.configuration.get("product_code", ""),
        )
        if not selected:
            raise ShippingProviderError("not_serviceable")
        content = {
            "packages": rates["packages"],
            "unitOfMeasurement": "metric",
            "isCustomsDeclarable": rates["isCustomsDeclarable"],
            "description": "; ".join(
                str(item.get("name", "")) for item in request.items
            )[:70]
            or "Merchandise",
        }
        if content["isCustomsDeclarable"]:
            content.update(
                declaredValue=float(request.declared_value),
                declaredValueCurrency=currency,
                exportDeclarations=[self._declaration(request)],
            )
        payload = {
            "plannedShippingDateAndTime": rates["plannedShippingDateAndTime"],
            "pickup": {
                "isRequested": provider.configuration.get("request_pickup") is True
            },
            "productCode": selected[1]["productCode"],
            "accounts": rates["accounts"],
            "customerReferences": [
                {"value": request.internal_shipment_id, "typeCode": "CU"}
            ],
            "customerDetails": {
                "shipperDetails": self._party(origin),
                "receiverDetails": self._party(request.destination),
            },
            "content": content,
            "outputImageProperties": {
                "encodingFormat": "pdf",
                "imageOptions": [
                    {"typeCode": "label", "isRequested": True},
                ],
            },
        }
        journal.save(phase="creating", product_code=selected[1]["productCode"])
        result = self._call(provider, "POST", "shipments", payload)
        awb = result.get("shipmentTrackingNumber")
        if not isinstance(awb, str) or not awb.strip():
            raise ShippingProviderError("booking_requires_reconciliation")
        journal.save(
            phase="created",
            awb=awb,
            dispatch_confirmation=result.get("dispatchConfirmationNumber", ""),
        )
        labels = [
            row
            for row in result.get("documents", [])
            if row.get("typeCode") == "label"
            and row.get("imageFormat", "").upper() == "PDF"
        ]
        if len(labels) != 1:
            raise ShippingProviderError("carrier_label_requires_reconciliation")
        try:
            label = base64.b64decode(labels[0]["content"], validate=True)
            if not label.startswith(b"%PDF-"):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise ShippingProviderError("invalid_carrier_label") from None
        journal.save(phase="ready")
        return ShipmentCreationResult(
            awb, awb, status="label_ready", label_content=label
        )

    def cancel_shipment(self, provider, shipment):
        # REST 3.4.1 exposes DELETE /pickups, but no shipment/postage void API.
        raise ShippingProviderError("shipment_void_requires_dhl_support")

    def track_shipment(self, provider, shipment):
        result = self._call(
            provider,
            "GET",
            "shipments/" + quote(shipment.tracking_number, safe="") + "/tracking",
            {"requestGMTOffsetPerEvent": "true"},
        )
        matches = [
            row
            for row in result.get("shipments", [])
            if row.get("shipmentTrackingNumber") == shipment.tracking_number
        ]
        if len(matches) != 1:
            raise ShippingProviderError("invalid_tracking_reference")
        known = {
            "PU": "picked_up",
            "PL": "in_transit",
            "DF": "in_transit",
            "AF": "in_transit",
            "AR": "in_transit",
            "DP": "in_transit",
            "WC": "out_for_delivery",
            "OK": "delivered",
            "NH": "delivery_failed",
            "BA": "delivery_failed",
        }
        events = []
        for event in matches[0].get("events", []):
            if event.get("typeCode") not in known or not event.get("GMTOffset"):
                continue
            occurred = parse_datetime(
                str(event.get("date", ""))
                + "T"
                + str(event.get("time", ""))
                + event["GMTOffset"]
            )
            if occurred and timezone.is_aware(occurred):
                events.append((occurred, event))
        if not events:
            raise ShippingProviderError("unknown_carrier_tracking_status")
        occurred, event = max(events, key=lambda row: row[0])
        return ShipmentTrackingResult(
            known[event["typeCode"]],
            occurred,
            description=str(event.get("description", "")),
        )
