"""USPS OAuth, Payments v3, Domestic Labels v3 and Tracking v3r2.

Only prepaid mainland domestic parcels are supported. Label reprint, rather
than repeated purchase, reconciles an uncertain creation request.
"""

import base64
import binascii
import hashlib
import json
from decimal import ROUND_UP, Decimal, InvalidOperation
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.core.cache import cache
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
from .regions import region_code


class NativeUSPSAdapter(BaseShippingProviderAdapter):
    image_info = {
        "imageType": "PDF",
        "labelType": "4X6LABEL",
        "receiptOption": "NONE",
        "returnLabel": False,
    }

    def __init__(self, transport=None, journal_factory=BookingJournal):
        self.transport = transport or request_carrier
        self.journal_factory = journal_factory

    @staticmethod
    def _host(provider):
        return (
            "https://apis-tem.usps.com/"
            if provider.configuration.get("sandbox")
            else "https://apis.usps.com/"
        )

    def _token(self, provider):
        data = values(provider, "usps_native")
        if not data.get("client_id") or not data.get("client_secret"):
            raise ShippingProviderError("missing_credentials")
        key = (
            "usps-oauth-"
            + hashlib.sha256(
                (self._host(provider) + json.dumps(data, sort_keys=True)).encode()
            ).hexdigest()
        )
        token = cache.get(key)
        if not token:
            _, response = self.transport(
                "POST",
                self._host(provider) + "oauth2/v3/token",
                {
                    "grant_type": "client_credentials",
                    "client_id": data["client_id"],
                    "client_secret": data["client_secret"],
                },
            )
            token = response.get("access_token")
            if not token:
                raise ShippingProviderError("authentication_failed")
            cache.set(
                key, token, max(1, min(int(response.get("expires_in", 300)) - 60, 3600))
            )
        return token, key

    def _call(self, provider, method, path, payload=None, extra_headers=None):
        token, key = self._token(provider)
        try:
            return self.transport(
                method,
                self._host(provider) + path,
                payload,
                {"Authorization": "Bearer " + token, **(extra_headers or {})},
            )
        except ShippingProviderError as error:
            if error.code == "http_401":
                cache.delete(key)
            raise

    def _payment(self, provider):
        data = values(provider, "usps_native")
        if not all(data.get(k) for k in ("crid", "mid", "eps_account_number")):
            raise ShippingProviderError("usps_eps_enrolment_required")
        role = {"CRID": data["crid"], "MID": data["mid"], "manifestMID": data["mid"]}
        _, response = self._call(
            provider,
            "POST",
            "payments/v3/payment-authorization",
            {
                "roles": [
                    {
                        **role,
                        "roleName": "PAYER",
                        "accountType": "EPS",
                        "accountNumber": data["eps_account_number"],
                    },
                    {**role, "roleName": "LABEL_OWNER"},
                ]
            },
        )
        token = response.get("paymentAuthorizationToken")
        if not token:
            raise ShippingProviderError("payment_authorization_failed")
        return token

    def check_health(self, provider):
        self._payment(provider)
        return True

    @staticmethod
    def _scope(origin, destination, currency, cod=False, reverse=False):
        if (
            cod
            or reverse
            or currency.upper() != "USD"
            or any(a.get("country_code") != "US" for a in (origin, destination))
        ):
            raise ShippingProviderError("domestic_usd_prepaid_only")
        # Territories and military routes may require customs.
        if any(
            region_code("US", a.get("state", ""))
            in {"AA", "AE", "AP", "AS", "GU", "MP", "PR", "VI"}
            for a in (origin, destination)
        ):
            raise ShippingProviderError("usps_customs_route_not_supported")

    @staticmethod
    def _measurements(package):
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        dimensions = package.get("dimensions", {})
        return {
            "weight": float(
                (positive(package["weight"]) / Decimal("0.45359237")).quantize(
                    Decimal("0.0001"), rounding=ROUND_UP
                )
            ),
            **{
                key: float(
                    (positive(dimensions.get(key)) / Decimal("2.54")).quantize(
                        Decimal("0.0001"), rounding=ROUND_UP
                    )
                )
                for key in ("length", "width", "height")
            },
        }

    @staticmethod
    def _options(provider, service):
        mail_class = service or provider.configuration.get(
            "mail_class", "USPS_GROUND_ADVANTAGE"
        )
        if mail_class not in {
            "USPS_GROUND_ADVANTAGE",
            "PRIORITY_MAIL",
            "PRIORITY_MAIL_EXPRESS",
        }:
            raise ShippingProviderError("unsupported_usps_mail_class")
        return {
            "mailClass": mail_class,
            "rateIndicator": provider.configuration.get("rate_indicator", "SP"),
            "processingCategory": provider.configuration.get(
                "processing_category", "MACHINABLE"
            ),
            "destinationEntryFacilityType": "NONE",
        }

    def get_rate(self, provider, request):
        origin = warehouse_address(request.warehouse)
        self._scope(
            origin, request.destination, request.currency, request.cod, request.reverse
        )
        data = values(provider, "usps_native")
        body = {
            "originZIPCode": origin["postal_code"],
            "destinationZIPCode": request.destination["postal_code"],
            **self._measurements(
                {
                    "weight": request.weight,
                    "dimensions": {
                        "length": request.length,
                        "width": request.width,
                        "height": request.height,
                    },
                }
            ),
            **self._options(provider, request.service_code),
            "priceType": provider.configuration.get("price_type", "COMMERCIAL"),
            "accountType": "EPS",
            "accountNumber": data.get("eps_account_number", ""),
        }
        _, result = self._call(provider, "POST", "prices/v3/base-rates/search", body)
        options = result.get("rateOptions", [])
        amounts = []
        for row in options:
            try:
                amount = Decimal(str(row["totalBasePrice"]))
                if amount.is_finite() and amount >= 0:
                    amounts.append(amount)
            except (KeyError, TypeError, InvalidOperation):
                continue
        return ShippingRateResult(
            bool(amounts),
            min(amounts) if amounts else None,
            "USD",
            error_code="" if amounts else "no_matching_rate",
        )

    @staticmethod
    def _address(source):
        name = str(source.get("recipient_name", "")).strip().split(" ", 1)
        result = {
            "firstName": name[0],
            "lastName": name[1] if len(name) > 1 else "",
            "streetAddress": source.get("address_line_1", ""),
            "secondaryAddress": source.get("address_line_2", ""),
            "city": source.get("city", ""),
            "state": region_code("US", source.get("state", "")),
            "ZIPCode": source.get("postal_code", "")[:5],
        }
        if not result["lastName"]:
            result["firm"] = result.pop("firstName")
            del result["lastName"]
        if (
            not (result.get("firstName") or result.get("firm"))
            or not result["streetAddress"]
            or len(result["state"]) != 2
            or len(result["ZIPCode"]) != 5
        ):
            raise ShippingProviderError("usps_address_requires_state_code_and_zip")
        return result

    def create_shipment(self, provider, request):
        origin = request.origin or warehouse_address(request.warehouse)
        self._scope(
            origin,
            request.destination,
            shipment_currency(request),
            request.cod,
            request.reverse,
        )
        if len(request.packages) != 1:
            raise ShippingProviderError("single_parcel_required")
        journal = self.journal_factory(request.internal_shipment_id, provider)
        mailing_date = (
            journal.data.get("mailing_date")
            or timezone.now()
            .astimezone(ZoneInfo("America/New_York"))
            .date()
            .isoformat()
        )
        body = {
            "imageInfo": self.image_info,
            "fromAddress": self._address(origin),
            "toAddress": self._address(request.destination),
            "packageDescription": {
                **self._measurements(request.packages[0]),
                **self._options(provider, request.service_code),
                "weightUOM": "lb",
                "dimensionsUOM": "in",
                "mailingDate": mailing_date,
            },
        }
        fingerprint = hashlib.sha256(
            json.dumps(body, sort_keys=True).encode()
        ).hexdigest()
        if journal.data.get("fingerprint") not in (None, fingerprint):
            raise ShippingProviderError("existing_booking_requires_reconciliation")
        headers = {
            "X-Payment-Authorization-Token": self._payment(provider),
            "X-Idempotency-Key": str(request.internal_shipment_id),
            "Accept": "application/vnd.usps.labels+json",
        }
        if journal.data.get("creation_started"):
            # USPS explicitly does NOT deduplicate create-label POSTs. Reprint only.
            _, response = self._call(
                provider,
                "POST",
                "labels/v3/label-reprint",
                {"imageInfo": self.image_info},
                headers,
            )
        else:
            journal.save(
                creation_started=True,
                fingerprint=fingerprint,
                mailing_date=mailing_date,
            )
            _, response = self._call(provider, "POST", "labels/v3/label", body, headers)
        metadata = response.get("labelMetadata") or response
        awb = metadata.get("trackingNumber")
        if not awb:
            raise ShippingProviderError("booking_requires_reconciliation")
        journal.save(tracking_number=awb)
        try:
            content = base64.b64decode(response.get("labelImage", ""), validate=True)
        except (ValueError, binascii.Error):
            raise ShippingProviderError("invalid_label") from None
        if not content.startswith(b"%PDF-"):
            raise ShippingProviderError("invalid_label")
        return ShipmentCreationResult(
            awb, awb, status="label_ready", label_content=content
        )

    def cancel_shipment(self, provider, shipment):
        _, result = self._call(
            provider,
            "DELETE",
            "labels/v3/label/" + quote(shipment.tracking_number, safe=""),
            extra_headers={"X-Payment-Authorization-Token": self._payment(provider)},
        )
        if result.get("status") != "CANCELED":
            raise ShippingProviderError("refund_or_cancellation_pending_confirmation")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        _, rows = self._call(
            provider,
            "POST",
            "tracking/v3r2/tracking",
            [{"trackingNumber": shipment.tracking_number}],
        )
        matches = (
            [r for r in rows if r.get("trackingNumber") == shipment.tracking_number]
            if isinstance(rows, list)
            else []
        )
        if len(matches) != 1:
            raise ShippingProviderError("shipment_not_found")
        row = matches[0]
        category = row.get("statusCategory", "").upper().replace(" ", "_")
        status = {
            "DELIVERED": "delivered",
            "IN_TRANSIT": "in_transit",
            "OUT_FOR_DELIVERY": "out_for_delivery",
            "PRE-SHIPMENT": "label_ready",
            "PRE_SHIPMENT": "label_ready",
            "ACCEPTED": "picked_up",
            "DELIVERY_ATTEMPT": "delivery_failed",
            "ALERT": "delivery_failed",
        }.get(category)
        events = row.get("trackingEvents") or []
        dated = []
        for event in events:
            at = parse_datetime(event.get("GMTTimestamp", ""))
            if at and timezone.is_aware(at):
                dated.append((at, event))
        if not status or not dated:
            raise ShippingProviderError("unmapped_tracking_status")
        at, event = max(dated, key=lambda e: e[0])
        return ShipmentTrackingResult(
            status,
            at,
            provider_event_id=f"{shipment.tracking_number}:{event.get('eventCode')}:{at.isoformat()}",
            location=event.get("eventCity", ""),
            description=row.get("statusSummary", ""),
        )
