"""Royal Mail Click & Drop OBA API. Retail charges use configured flat methods.

Click & Drop is a fulfilment API, not the separate Royal Mail Tracking API.
Never infer customer delivery from an order being marked despatched.
"""

import base64
import binascii
from decimal import ROUND_CEILING, Decimal
from urllib.parse import quote

from ..credentials import values
from ..services.packages import warehouse_address
from .base import (
    BaseShippingProviderAdapter,
    ShipmentCancellationResult,
    ShipmentCreationResult,
    ShippingProviderError,
    ShippingRateResult,
)
from .carrier_http import request_carrier, request_pdf
from .easypost import positive
from .native import BookingJournal, shipment_currency


class NativeRoyalMailAdapter(BaseShippingProviderAdapter):
    base_url = "https://api.parcel.royalmail.com/api/v1/"

    def __init__(
        self,
        transport=None,
        journal_factory=BookingJournal,
        label_transport=request_pdf,
    ):
        self.transport = transport or request_carrier
        self.journal_factory = journal_factory
        self.label_transport = label_transport

    def _headers(self, provider):
        key = values(provider, "royal_mail_native").get("api_key")
        if not key:
            raise ShippingProviderError("missing_credentials")
        return {"Authorization": key}

    def _call(self, provider, method, path, payload=None):
        return self.transport(
            method, self.base_url + path, payload, self._headers(provider)
        )[1]

    def check_health(self, provider):
        result = self._call(provider, "GET", "orders", {"pageSize": 1})
        if not isinstance(result, dict) or not isinstance(result.get("orders"), list):
            raise ShippingProviderError("invalid_health_response")
        return True

    def get_rate(self, provider, request):
        from apps.shipping.models import ShippingMethod

        if (
            request.cod
            or request.reverse
            or request.currency != "GBP"
            or request.warehouse.country_code != "GB"
            or request.destination.get("country_code") != "GB"
        ):
            return ShippingRateResult(
                False, currency=request.currency, error_code="domestic_gb_prepaid_only"
            )
        amounts = []
        methods = (
            ShippingMethod.objects.filter(
                seller_id=request.warehouse.seller_id,
                provider_id=provider.pk,
                is_active=True,
                zone__is_active=True,
                currency="GBP",
                kind__in=("flat", "free"),
                service_code=request.service_code,
                minimum_order__lte=request.declared_value,
            )
            .select_related("zone")
            .prefetch_related("rates")
        )
        for method in methods:
            if not method.zone.matches(request.destination) or not method.service_code:
                continue
            if method.kind == "free":
                amounts.append(Decimal("0.00"))
            else:
                for rate in method.rates.all():
                    if (
                        rate.is_active
                        and rate.minimum_weight <= request.weight
                        and (
                            rate.maximum_weight is None
                            or request.weight <= rate.maximum_weight
                        )
                    ):
                        amounts.append(
                            (rate.amount + rate.per_kg * request.weight).quantize(
                                Decimal("0.01")
                            )
                        )
        return ShippingRateResult(
            bool(amounts),
            min(amounts) if amounts else None,
            "GBP",
            error_code="" if amounts else "configure_flat_rate_method_for_click_drop",
        )

    def create_shipment(self, provider, request):
        origin = request.origin or warehouse_address(request.warehouse)
        if (
            request.cod
            or request.reverse
            or any(a.get("country_code") != "GB" for a in (origin, request.destination))
        ):
            raise ShippingProviderError("domestic_gb_prepaid_only")
        if len(request.packages) != 1 or shipment_currency(request) != "GBP":
            raise ShippingProviderError("single_parcel_gbp_required")
        if provider.configuration.get("oba_account_confirmed") is not True:
            raise ShippingProviderError("click_drop_oba_account_required")
        service = request.service_code or provider.configuration.get("service_code")
        if not service:
            raise ShippingProviderError("carrier_service_code_required")
        journal = self.journal_factory(request.internal_shipment_id, provider)
        reference = str(request.internal_shipment_id)
        identifier = journal.data.get("order_id")
        response = None
        if journal.data.get("creation_started") and not identifier:
            rows = self._call(provider, "GET", "orders/" + quote(reference, safe=""))
            rows = (
                [row for row in rows if row.get("orderReference") == reference]
                if isinstance(rows, list)
                else []
            )
            if len(rows) != 1 or not rows[0].get("orderIdentifier"):
                raise ShippingProviderError("existing_booking_requires_reconciliation")
            identifier = str(rows[0]["orderIdentifier"])
            journal.save(order_id=identifier)
        if not identifier:
            destination = request.destination
            package = request.packages[0]
            if (
                package.get("weight_unit", "kg") != "kg"
                or package.get("dimension_unit", "cm") != "cm"
            ):
                raise ShippingProviderError("unsupported_package_units")
            grams = int(
                (positive(package["weight"]) * 1000).to_integral_value(
                    rounding=ROUND_CEILING
                )
            )
            postage = {"serviceCode": service}
            if provider.configuration.get("shipping_account_name"):
                postage["shippingAccountName"] = provider.configuration[
                    "shipping_account_name"
                ]
            shipping = request.seller_order.shipping_total
            tax = getattr(request.seller_order, "tax_total", Decimal("0"))
            subtotal = request.declared_value - shipping - tax
            if subtotal < 0:
                raise ShippingProviderError("invalid_order_totals")
            body = {
                "orderReference": reference,
                "orderDate": request.seller_order.created_at.isoformat(),
                "recipient": {
                    "address": {
                        "fullName": destination.get("recipient_name", ""),
                        "addressLine1": destination["address_line_1"],
                        "addressLine2": destination.get("address_line_2", ""),
                        "city": destination["city"],
                        "county": destination.get("state", ""),
                        "postcode": destination["postal_code"],
                        "countryCode": "GB",
                    },
                    "phoneNumber": destination.get("mobile_number", ""),
                    "emailAddress": destination.get("email", ""),
                },
                "packages": [
                    {
                        "weightInGrams": grams,
                        "packageFormatIdentifier": provider.configuration.get(
                            "package_format", "parcel"
                        ),
                    }
                ],
                "subtotal": float(subtotal),
                "shippingCostCharged": float(shipping),
                "total": float(request.declared_value),
                "currencyCode": "GBP",
                "orderTax": float(tax),
                "postageDetails": postage,
                "label": {"includeLabelInResponse": True},
            }
            journal.save(creation_started=True)
            result = self._call(provider, "POST", "orders", {"items": [body]})
            rows = result.get("createdOrders") or []
            if len(rows) != 1 or not rows[0].get("orderIdentifier"):
                raise ShippingProviderError("booking_requires_reconciliation")
            response = rows[0]
            identifier = str(response["orderIdentifier"])
            journal.save(order_id=identifier)
        if response is None:
            rows = self._call(provider, "GET", "orders/" + quote(identifier, safe=""))
            if not isinstance(rows, list) or len(rows) != 1:
                raise ShippingProviderError("invalid_booking_response")
            response = rows[0]
        awb = response.get("trackingNumber") or next(
            (
                r.get("trackingNumber")
                for r in response.get("packages", [])
                if r.get("trackingNumber")
            ),
            "",
        )
        if not awb:
            raise ShippingProviderError("tracked_service_required")
        if response.get("labelErrors"):
            raise ShippingProviderError("label_not_ready")
        try:
            content = (
                base64.b64decode(response["label"], validate=True)
                if response.get("label")
                else self.label_transport(
                    self.base_url + "orders/" + quote(identifier, safe="") + "/label",
                    self._headers(provider),
                )
            )
        except (ValueError, binascii.Error):
            raise ShippingProviderError("invalid_label") from None
        if not content.startswith(b"%PDF-"):
            raise ShippingProviderError("invalid_label")
        return ShipmentCreationResult(
            identifier, awb, status="label_ready", label_content=content
        )

    def cancel_shipment(self, provider, shipment):
        result = self._call(
            provider,
            "DELETE",
            "orders/" + quote(str(shipment.provider_shipment_id), safe=""),
        )
        if result.get("errors") or not any(
            str(r.get("orderIdentifier")) == str(shipment.provider_shipment_id)
            for r in result.get("deletedOrders", [])
        ):
            raise ShippingProviderError("cancellation_not_confirmed")
        return ShipmentCancellationResult("cancelled")

    def track_shipment(self, provider, shipment):
        raise ShippingProviderError("click_drop_has_no_delivery_tracking_api")
