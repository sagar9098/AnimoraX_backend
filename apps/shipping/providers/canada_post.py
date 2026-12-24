"""Canada Post contract REST shipping v8, rating v4 and tracking v2.

Domestic CAD, one parcel, paid to the merchant's contract account. Transmit
is performed by Create Shipment; no unmanifested paid label is returned.
"""

import base64
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request
from xml.etree import ElementTree as ET

from apps.common.outbound import urlopen

from ..credentials import values
from ..services.packages import warehouse_address
from .base import (
    BaseShippingProviderAdapter,
    ShipmentCreationResult,
    ShipmentTrackingResult,
    ShippingProviderError,
    ShippingRateResult,
)
from .carrier_http import request_pdf
from .easypost import positive
from .native import BookingJournal, shipment_currency
from .regions import region_code


def request_xml(method, url, payload=None, headers=None):
    try:
        with urlopen(
            Request(url, data=payload, method=method, headers=headers or {}), timeout=20
        ) as response:
            raw = response.read(2_000_001)
            status = response.status
        if (
            len(raw) > 2_000_000
            or b"<!DOCTYPE" in raw.upper()
            or b"<!ENTITY" in raw.upper()
        ):
            raise ShippingProviderError("invalid_response")
        root = ET.fromstring(raw) if raw else ET.Element("empty")
        if root.tag.rsplit("}", 1)[-1] == "messages":
            raise ShippingProviderError("provider_rejected")
        return status, root
    except HTTPError as error:
        raise ShippingProviderError(f"http_{error.code}") from None
    except (URLError, TimeoutError, OSError):
        raise ShippingProviderError("network_error") from None
    except ET.ParseError:
        raise ShippingProviderError("invalid_response") from None


def add(parent, tag, value):
    ET.SubElement(parent, tag).text = str(value)


def find(root, key):
    return root.findtext(".//{*}" + key, "")


class NativeCanadaPostAdapter(BaseShippingProviderAdapter):
    def __init__(
        self,
        transport=None,
        journal_factory=BookingJournal,
        label_transport=request_pdf,
    ):
        self.transport = transport or request_xml
        self.journal_factory = journal_factory
        self.label_transport = label_transport

    @staticmethod
    def _host(provider):
        return (
            "https://ct.soa-gw.canadapost.ca"
            if provider.configuration.get("sandbox")
            else "https://soa-gw.canadapost.ca"
        )

    def _headers(self, provider, media):
        data = values(provider, "canada_post_native")
        if not all(
            data.get(k)
            for k in ("username", "password", "customer_number", "contract_id")
        ):
            raise ShippingProviderError("missing_credentials")
        auth = base64.b64encode(
            (data["username"] + ":" + data["password"]).encode()
        ).decode()
        return {
            "Authorization": "Basic " + auth,
            "Accept": media,
            "Content-Type": media,
            "Accept-Language": "en-CA",
        }

    def _call(
        self,
        provider,
        method,
        path,
        root=None,
        media="application/vnd.cpc.shipment-v8+xml",
    ):
        return self.transport(
            method,
            self._host(provider) + path,
            ET.tostring(root, encoding="utf-8") if root is not None else None,
            self._headers(provider, media),
        )

    def _path(self, provider):
        customer = values(provider, "canada_post_native")["customer_number"]
        customer = quote(customer, safe="")
        return f"/rs/{customer}/{customer}/shipment"

    def check_health(self, provider):
        self._call(
            provider,
            "GET",
            "/rs/ship/service/DOM.EP?country=CA",
            media="application/vnd.cpc.ship.rate-v4+xml",
        )
        return True

    @staticmethod
    def _scope(origin, destination, currency, cod=False, reverse=False):
        if (
            cod
            or reverse
            or currency != "CAD"
            or any(a.get("country_code") != "CA" for a in (origin, destination))
        ):
            raise ShippingProviderError("domestic_cad_prepaid_only")
        for location in (origin, destination):
            region_code("CA", location.get("state", ""))

    @staticmethod
    def _package(parent, package):
        if (
            package.get("weight_unit", "kg") != "kg"
            or package.get("dimension_unit", "cm") != "cm"
        ):
            raise ShippingProviderError("unsupported_package_units")
        details = ET.SubElement(parent, "parcel-characteristics")
        add(details, "weight", positive(package["weight"]))
        dims = ET.SubElement(details, "dimensions")
        for key in ("length", "width", "height"):
            add(dims, key, positive(package.get("dimensions", {}).get(key)))

    def get_rate(self, provider, request):
        origin = warehouse_address(request.warehouse)
        self._scope(
            origin, request.destination, request.currency, request.cod, request.reverse
        )
        data = values(provider, "canada_post_native")
        root = ET.Element(
            "mailing-scenario", {"xmlns": "http://www.canadapost.ca/ws/ship/rate-v4"}
        )
        add(root, "customer-number", data["customer_number"])
        add(root, "contract-id", data["contract_id"])
        self._package(
            root,
            {
                "weight": request.weight,
                "dimensions": {
                    "length": request.length,
                    "width": request.width,
                    "height": request.height,
                },
            },
        )
        add(root, "origin-postal-code", origin["postal_code"].replace(" ", ""))
        destination = ET.SubElement(ET.SubElement(root, "destination"), "domestic")
        add(
            destination,
            "postal-code",
            request.destination["postal_code"].replace(" ", ""),
        )
        service = request.service_code or provider.configuration.get("service_code")
        if not service:
            raise ShippingProviderError("carrier_service_code_required")
        add(ET.SubElement(root, "services"), "service-code", service)
        _, response = self._call(
            provider,
            "POST",
            "/rs/ship/price",
            root,
            "application/vnd.cpc.ship.rate-v4+xml",
        )
        matches = [
            r
            for r in response.findall(".//{*}price-quote")
            if find(r, "service-code") == service
        ]
        if len(matches) != 1:
            return ShippingRateResult(
                False, currency="CAD", error_code="no_matching_rate"
            )
        try:
            amount = Decimal(find(matches[0], "due"))
            if not amount.is_finite() or amount < 0:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ShippingProviderError("invalid_carrier_rate") from None
        return ShippingRateResult(True, amount, "CAD")

    @staticmethod
    def _address(parent, name, source):
        element = ET.SubElement(parent, name)
        add(element, "name", source.get("recipient_name", ""))
        if name == "sender":
            add(
                element,
                "company",
                source.get("company") or source.get("recipient_name", ""),
            )
            if not source.get("mobile_number"):
                raise ShippingProviderError("sender_phone_required")
            add(element, "contact-phone", source["mobile_number"])
        address = ET.SubElement(element, "address-details")
        for key, value in (
            ("address-line-1", source.get("address_line_1", "")),
            ("city", source.get("city", "")),
            ("prov-state", region_code("CA", source.get("state", ""))),
            ("country-code", "CA"),
            ("postal-zip-code", source.get("postal_code", "").replace(" ", "")),
        ):
            if not value:
                raise ShippingProviderError("complete_shipping_address_required")
            add(address, key, value)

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
        service = request.service_code or provider.configuration.get("service_code")
        if not service:
            raise ShippingProviderError("carrier_service_code_required")
        journal = self.journal_factory(request.internal_shipment_id, provider)
        identifier = journal.data.get("shipment_id")
        if journal.data.get("creation_started") and not identifier:
            _, recovered = self._call(
                provider,
                "GET",
                self._path(provider)
                + "?requestId="
                + quote(str(request.internal_shipment_id).replace("-", ""), safe=""),
            )
            links = [
                link.get("href", "")
                for link in recovered.findall(".//{*}link")
                if link.get("rel") == "shipment"
            ]
            expected = self._host(provider) + self._path(provider) + "/"
            if (
                len(links) != 1
                or not links[0].startswith(expected)
                or not links[0][len(expected) :].isdigit()
            ):
                raise ShippingProviderError("existing_booking_requires_reconciliation")
            identifier = links[0][len(expected) :]
            journal.save(shipment_id=identifier)

        if not identifier:
            root = ET.Element(
                "shipment", {"xmlns": "http://www.canadapost.ca/ws/shipment-v8"}
            )
            add(
                root,
                "customer-request-id",
                str(request.internal_shipment_id).replace("-", ""),
            )
            # The v8 transmit element must be namespace-prefixed.
            ET.register_namespace("v8", "http://www.canadapost.ca/ws/shipment-v8")
            add(
                root,
                "{http://www.canadapost.ca/ws/shipment-v8}transmit-shipment",
                "true",
            )
            add(
                root, "requested-shipping-point", origin["postal_code"].replace(" ", "")
            )
            if provider.configuration.get("scheduled_pickup") is True:
                add(root, "cpc-pickup-indicator", "true")
            spec = ET.SubElement(root, "delivery-spec")
            add(spec, "service-code", service)
            self._address(spec, "sender", origin)
            self._address(spec, "destination", request.destination)
            self._package(spec, request.packages[0])
            prefs = ET.SubElement(spec, "print-preferences")
            add(prefs, "output-format", "4x6")
            preferences = ET.SubElement(spec, "preferences")
            add(preferences, "show-packing-instructions", "false")
            settlement = ET.SubElement(spec, "settlement-info")
            add(
                settlement,
                "contract-id",
                values(provider, "canada_post_native")["contract_id"],
            )
            add(settlement, "intended-method-of-payment", "Account")
            refs = ET.SubElement(spec, "references")
            add(
                refs,
                "customer-ref-1",
                str(request.internal_shipment_id).replace("-", ""),
            )
            journal.save(creation_started=True)
            _, result = self._call(provider, "POST", self._path(provider), root)
            identifier = find(result, "shipment-id")
            if not identifier:
                raise ShippingProviderError("booking_requires_reconciliation")
            journal.save(
                shipment_id=identifier, tracking_pin=find(result, "tracking-pin")
            )
        else:
            _, result = self._call(
                provider, "GET", self._path(provider) + "/" + quote(identifier, safe="")
            )
        tracking = find(result, "tracking-pin") or journal.data.get("tracking_pin")
        links = [
            link for link in result.findall(".//{*}link") if link.get("rel") == "label"
        ]
        if not tracking or not links:
            raise ShippingProviderError("label_not_ready")
        link = links[0].get("href", "")
        parsed = urlparse(link)
        if (
            parsed.scheme != "https"
            or parsed.netloc != urlparse(self._host(provider)).netloc
            or not parsed.path.startswith("/rs/artifact/")
        ):
            raise ShippingProviderError("invalid_label_url")
        content = self.label_transport(link, self._headers(provider, "application/pdf"))
        return ShipmentCreationResult(
            identifier, tracking, status="label_ready", label_content=content
        )

    def cancel_shipment(self, provider, shipment):
        # Transmitted labels require an approved refund, not a DELETE/void request.
        raise ShippingProviderError("transmitted_label_requires_carrier_refund")

    def track_shipment(self, provider, shipment):
        _, root = self._call(
            provider,
            "GET",
            "/vis/track/pin/" + quote(shipment.tracking_number, safe="") + "/detail",
            media="application/vnd.cpc.track-v2+xml",
        )
        events = root.findall(".//{*}occurrence")
        offsets = {
            "EST": -5,
            "EDT": -4,
            "CST": -6,
            "CDT": -5,
            "MST": -7,
            "MDT": -6,
            "PST": -8,
            "PDT": -7,
            "AST": -4,
            "ADT": -3,
            "NST": -3.5,
            "NDT": -2.5,
            "UTC": 0,
            "GMT": 0,
        }
        dated = []
        for event in events:
            zone = find(event, "event-time-zone")
            try:
                at = datetime.fromisoformat(
                    find(event, "event-date") + "T" + find(event, "event-time")
                )
                at = at.replace(tzinfo=dt_timezone(timedelta(hours=offsets[zone])))
                dated.append((at, event))
            except (KeyError, ValueError):
                continue
        if not dated:
            raise ShippingProviderError("tracking_timestamp_unavailable")
        at, event = max(dated, key=lambda e: e[0])
        description = find(event, "event-description")
        text = description.casefold()
        status = (
            "out_for_delivery"
            if "out for delivery" in text
            else "delivery_failed"
            if "notice" in text or "attempt" in text or "return" in text
            else "delivered"
            if text.startswith(("delivered", "item delivered"))
            else "in_transit"
            if "transit" in text or "processed" in text
            else "picked_up"
            if "accepted" in text or "picked up" in text
            else "label_ready"
            if "electronic" in text
            else None
        )
        if not status:
            raise ShippingProviderError("unmapped_tracking_status")
        return ShipmentTrackingResult(
            status,
            at,
            provider_event_id=find(event, "event-identifier") + ":" + at.isoformat(),
            location=find(event, "event-location"),
            description=description,
        )
