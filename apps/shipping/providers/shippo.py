"""Direct Shippo shipments, rate purchases, tracking and label refunds."""

import hashlib
import hmac
import json
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..credentials import payload as credential_payload
from ..services.packages import customs_for_items, warehouse_address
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


class NativeShippoAdapter(BaseShippingProviderAdapter):
    base_url = "https://api.goshippo.com/"
    tracking_statuses = {
        "PRE_TRANSIT": "label_ready",
        "TRANSIT": "in_transit",
        "DELIVERED": "delivered",
        "RETURNED": "delivery_failed",
        "FAILURE": "delivery_failed",
    }

    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_json
        self.journal_factory = journal_factory

    def _call(self, provider, method, path, payload=None):
        token = credential_payload(provider, "shippo_native").strip()
        if not token:
            raise ShippingProviderError("missing_credentials")
        _, response = self.transport(
            method,
            self.base_url + path,
            payload,
            {
                "Authorization": "ShippoToken " + token,
                "SHIPPO-API-VERSION": "2018-02-08",
            },
        )
        if not isinstance(response, dict) or response.get("error"):
            raise ShippingProviderError("provider_rejected")
        return response

    def check_health(self, provider):
        self._call(provider, "GET", "carrier_accounts/")
        return True

    def _body(
        self,
        provider,
        origin,
        destination,
        package,
        *,
        reverse=False,
        reference="",
        customs=None,
    ):
        dimensions = package.get("dimensions", {})
        body = {
            "address_from": address(origin),
            "address_to": address(destination),
            "parcels": [
                {
                    "length": str(positive(dimensions.get("length"))),
                    "width": str(positive(dimensions.get("width"))),
                    "height": str(positive(dimensions.get("height"))),
                    "distance_unit": "cm",
                    "weight": str(positive(package.get("weight"))),
                    "mass_unit": "kg",
                }
            ],
            "async": False,
            "metadata": reference,
            "extra": {"is_return": reverse},
        }
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        accounts = provider.configuration.get("carrier_accounts")
        if accounts:
            if not isinstance(accounts, list) or not all(
                isinstance(value, str) and value for value in accounts
            ):
                raise ShippingProviderError("invalid_carrier_accounts")
            body["carrier_accounts"] = accounts
        if origin["country_code"].upper() != destination["country_code"].upper():
            signer = provider.configuration.get("customs_signer")
            eel = provider.configuration.get("eel_pfc")
            if (
                not signer
                or provider.configuration.get("customs_certify") is not True
                or not eel
                or not customs
                or not customs.get("items")
            ):
                raise ShippingProviderError("customs_declaration_required")
            entries = []
            for item in customs["items"]:
                quantity = positive(item["quantity"])
                if (
                    quantity != quantity.to_integral_value()
                    or not item.get("hs_code")
                    or not item.get("country_of_origin")
                ):
                    raise ShippingProviderError("invalid_customs_item")
                entries.append(
                    {
                        "description": item["name"],
                        "quantity": int(quantity),
                        "mass_unit": "kg",
                        "net_weight": str(positive(item["weight"]) * quantity),
                        "value_amount": str(positive(item["unit_price"]) * quantity),
                        "value_currency": customs["currency"],
                        "tariff_number": item["hs_code"],
                        "origin_country": item["country_of_origin"],
                    }
                )
            body["customs_declaration"] = {
                "certify": True,
                "certify_signer": signer,
                "contents_type": "RETURN_MERCHANDISE" if reverse else "MERCHANDISE",
                "non_delivery_option": "RETURN",
                "eel_pfc": eel,
                "incoterm": "DDP" if customs.get("incoterm") == "DDP" else "DDU",
                "items": entries,
            }
        return body

    def _rates(self, provider, response, currency, service_code, reverse=False):
        rows = response.get("rates", [])
        if not any(
            str(row.get("currency", "")).upper() == currency.upper() for row in rows
        ) and response.get("object_id"):
            data = self._call(
                provider,
                "GET",
                f"shipments/{quote(response['object_id'], safe='')}/rates/"
                f"{quote(currency.upper(), safe='')}/",
            )
            rows = data.get("results", [])
        matches = []
        for row in rows:
            service = (row.get("servicelevel") or {}).get("token")
            if service_code and service != service_code:
                continue
            if reverse and service not in provider.configuration.get(
                "return_services", []
            ):
                continue
            if str(row.get("currency", "")).upper() != currency.upper():
                continue
            try:
                amount = Decimal(str(row["amount"]))
                if not amount.is_finite() or amount < 0 or not row.get("object_id"):
                    continue
            except (KeyError, ValueError, TypeError, InvalidOperation):
                continue
            matches.append((amount, row))
        return min(matches, key=lambda row: row[0]) if matches else None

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
        customs = customs_for_items(
            request.items, origin, destination, request.currency
        )
        payload = self._body(
            provider,
            origin,
            destination,
            {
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
            "shippo-rates-"
            + hashlib.sha256(
                (
                    credential_payload(provider, "shippo_native")
                    + json.dumps(payload, sort_keys=True, default=str)
                ).encode()
            ).hexdigest()
        )
        response = cache.get(key)
        if response is None:
            response = self._call(provider, "POST", "shipments/", payload)
            cache.set(key, response, 60)
        selected = self._rates(
            provider, response, request.currency, request.service_code, request.reverse
        )
        if selected is None:
            return ShippingRateResult(
                False, currency=request.currency, error_code="not_serviceable"
            )
        amount, row = selected
        days = row.get("estimated_days")
        return ShippingRateResult(
            True,
            rate=amount,
            currency=request.currency,
            estimated_days=days if isinstance(days, int) else None,
        )

    def create_shipment(self, provider, request):
        if request.cod:
            raise ShippingProviderError("cod_not_supported_by_adapter")
        if len(request.packages) != 1:
            raise ShippingProviderError("one_package_required")
        journal = self.journal_factory(
            request.internal_shipment_id, provider, request.reverse
        )
        if not journal.data.get("shipment_id"):
            payload = self._body(
                provider,
                request.origin or warehouse_address(request.warehouse),
                request.destination,
                request.packages[0],
                reverse=request.reverse,
                reference=request.internal_shipment_id,
                customs=request.customs,
            )
            response = self._call(provider, "POST", "shipments/", payload)
            if (
                not isinstance(response.get("object_id"), str)
                or not response["object_id"]
            ):
                raise ShippingProviderError("invalid_shipment_reference")
            journal.save(shipment_id=response["object_id"], phase="rated")
        if (
            not journal.data.get("transaction_id")
            and journal.data.get("phase") == "purchasing"
        ):
            # Do not assume a failed POST means no postage was purchased.
            response = self._call(
                provider, "GET", "transactions/", {"rate": journal.data["rate_id"]}
            )
            matches = [
                row
                for row in response.get("results", [])
                if row.get("metadata") == request.internal_shipment_id
            ]
            if len(matches) != 1:
                raise ShippingProviderError("postage_purchase_requires_reconciliation")
            journal.save(transaction_id=matches[0]["object_id"])
        if not journal.data.get("transaction_id"):
            response = self._call(
                provider,
                "GET",
                "shipments/" + quote(journal.data["shipment_id"], safe="") + "/",
            )
            selected = self._rates(
                provider,
                response,
                request.seller_order.order.currency,
                request.service_code,
                request.reverse,
            )
            if selected is None:
                raise ShippingProviderError("not_serviceable")
            journal.save(rate_id=selected[1]["object_id"], phase="purchasing")
            response = self._call(
                provider,
                "POST",
                "transactions/",
                {
                    "rate": journal.data["rate_id"],
                    "label_file_type": "PDF",
                    "async": False,
                    "metadata": request.internal_shipment_id,
                },
            )
            if not response.get("object_id"):
                raise ShippingProviderError("postage_purchase_requires_reconciliation")
            journal.save(transaction_id=response["object_id"])
        response = self._call(
            provider,
            "GET",
            "transactions/" + quote(journal.data["transaction_id"], safe="") + "/",
        )
        label, awb = response.get("label_url"), response.get("tracking_number")
        if (
            response.get("status") != "SUCCESS"
            or not isinstance(label, str)
            or not label.startswith("https://")
            or not awb
        ):
            raise ShippingProviderError("postage_purchase_unconfirmed")
        journal.save(phase="ready", label_url=label, awb=str(awb))
        return ShipmentCreationResult(
            journal.data["transaction_id"],
            str(awb),
            status="label_ready",
            label_url=label,
        )

    def cancel_shipment(self, provider, shipment):
        transaction_id = shipment.provider_shipment_id
        response = self._call(
            provider, "GET", "transactions/" + quote(transaction_id, safe="") + "/"
        )
        if response.get("status") == "REFUNDED":
            return ShipmentCancellationResult("cancelled")
        if response.get("status") in {"REFUNDPENDING", "REFUNDREJECTED"}:
            raise ShippingProviderError("postage_refund_" + response["status"].lower())
        journal = self.journal_factory(str(shipment.pk), provider)
        if journal.data.get("refund_id"):
            result = self._call(
                provider,
                "GET",
                "refunds/" + quote(journal.data["refund_id"], safe="") + "/",
            )
            if result.get("status") == "SUCCESS":
                return ShipmentCancellationResult("cancelled")
            raise ShippingProviderError("postage_refund_pending")
        if journal.data.get("refund_request_sent"):
            raise ShippingProviderError("postage_refund_requires_reconciliation")
        journal.save(refund_request_sent=True)
        result = self._call(
            provider,
            "POST",
            "refunds/",
            {"transaction": transaction_id, "async": False},
        )
        if isinstance(result.get("object_id"), str) and result["object_id"]:
            journal.save(refund_id=result["object_id"])
        if result.get("status") != "SUCCESS":
            raise ShippingProviderError("postage_refund_pending")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        transaction = self._call(
            provider,
            "GET",
            "transactions/" + quote(shipment.provider_shipment_id, safe="") + "/",
        )
        if transaction.get("status") == "REFUNDED":
            return ShipmentTrackingResult(
                "cancelled",
                timezone.now(),
                description="Carrier postage refund confirmed",
            )
        rate = transaction.get("rate")
        if isinstance(rate, str):
            rate = self._call(provider, "GET", "rates/" + quote(rate, safe="") + "/")
        if not isinstance(rate, dict) or not rate.get("provider"):
            raise ShippingProviderError("tracking_carrier_missing")
        carrier = str(rate["provider"]).lower()
        result = self._call(
            provider,
            "GET",
            f"tracks/{quote(carrier, safe='')}/"
            f"{quote(shipment.tracking_number, safe='')}",
        )
        entity = self.normalize_webhook({"event": "track_updated", "data": result})[
            "shipment"
        ]
        if not entity.get("status"):
            raise ShippingProviderError("unknown_carrier_tracking_status")
        return ShipmentTrackingResult(
            entity["status"],
            parse_datetime(entity["occurred_at"]),
            description=entity.get("description", ""),
        )

    @classmethod
    def normalize_webhook(cls, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            raise ShippingProviderError("invalid_tracking_payload")
        data = payload["data"]
        if not data.get("tracking_number"):
            raise ShippingProviderError("invalid_tracking_reference")
        status = data.get("tracking_status") or {}
        entity = {"tracking_number": str(data["tracking_number"])}
        if (
            payload.get("event") == "transaction_updated"
            and data.get("status") == "REFUNDED"
        ):
            occurred = data.get("object_updated")
            if not isinstance(occurred, str) or parse_datetime(occurred) is None:
                raise ShippingProviderError("invalid_tracking_timestamp")
            entity.update(
                status="cancelled",
                occurred_at=occurred,
                description="Carrier postage refund confirmed",
            )
            return {"event": "tracking.updated", "shipment": entity}
        if (
            payload.get("event") != "track_updated"
            or not isinstance(status, dict)
            or status.get("status") not in cls.tracking_statuses
        ):
            return {"event": "tracking.unmapped", "shipment": entity}
        occurred = status.get("status_date")
        if not isinstance(occurred, str) or parse_datetime(occurred) is None:
            raise ShippingProviderError("invalid_tracking_timestamp")
        normalized = cls.tracking_statuses[status["status"]]
        if (status.get("substatus") or {}).get("code") == "out_for_delivery":
            normalized = "out_for_delivery"
        entity.update(
            status=normalized,
            occurred_at=occurred,
            description=str(status.get("status_details", "")),
        )
        return {"event": "tracking.updated", "shipment": entity}

    @staticmethod
    def verify_webhook(secret, raw_body, headers):
        try:
            values = dict(
                part.split("=", 1)
                for part in headers["Shippo-Auth-Signature"].split(",")
            )
            sent = int(values["t"])
            age = timezone.now().timestamp() - sent
            if not -30 <= age <= 300:
                raise ValueError
            expected = hmac.new(
                secret.encode(), str(sent).encode() + b"." + raw_body, hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(expected.encode(), values["v1"].encode()):
                raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ShippingProviderError("invalid_webhook_signature") from None
