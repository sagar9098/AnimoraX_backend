from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from apps.shipping.models import ShippingServiceArea

from .base import (
    BaseShippingProviderAdapter,
    ShipmentCancellationResult,
    ShipmentCreationResult,
    ShipmentTrackingResult,
    ShippingProviderError,
    ShippingRateResult,
)

MONEY = Decimal("0.01")


class ManualShippingAdapter(BaseShippingProviderAdapter):
    def check_health(self, provider):
        return True

    def get_rate(self, provider, request):
        destination = request.destination
        candidates = ShippingServiceArea.objects.filter(
            provider=provider,
            is_active=True,
            country_code__iexact=destination["country_code"],
        )
        matched = None
        matched_specificity = -1
        for area in candidates:
            if area.state and area.state != destination.get("state", "").casefold():
                continue
            if area.city and area.city != destination.get("city", "").casefold():
                continue
            if (
                area.postal_code
                and area.postal_code != destination.get("postal_code", "").casefold()
            ):
                continue
            if request.weight < area.minimum_weight:
                continue
            if area.maximum_weight and request.weight > area.maximum_weight:
                continue
            if request.cod and not area.supports_cod:
                continue
            if request.reverse and not area.supports_reverse_pickup:
                continue
            specificity = sum(
                bool(value) for value in (area.state, area.city, area.postal_code)
            )
            if specificity > matched_specificity:
                matched = area
                matched_specificity = specificity
        if matched is None:
            return ShippingRateResult(
                serviceable=False,
                error_code="outside_service_area",
            )
        configuration = provider.configuration
        base_rate = Decimal(str(configuration.get("base_rate", "0")))
        per_kg_rate = Decimal(str(configuration.get("per_kg_rate", "0")))
        rate = (base_rate + per_kg_rate * request.weight).quantize(
            MONEY,
            rounding=ROUND_HALF_UP,
        )
        return ShippingRateResult(
            serviceable=True,
            rate=rate,
            currency=str(configuration.get("currency") or request.currency).upper(),
            estimated_days=int(configuration.get("estimated_days", 3)),
            supports_cod=matched.supports_cod,
        )

    def create_shipment(self, provider, request):
        if provider.configuration.get("fail_shipment_creation"):
            raise ShippingProviderError("shipment_creation_failed")
        suffix = request.internal_shipment_id.replace("-", "")[:24].upper()
        from apps.shipping.services.labels import manual_label

        return ShipmentCreationResult(
            provider_shipment_id=f"{provider.code}-{suffix}",
            tracking_number=f"AXTRK{suffix}",
            status="label_ready",
            label_content=manual_label(provider, request, f"AXTRK{suffix}"),
            label_format="pdf",
        )

    def cancel_shipment(self, provider, shipment):
        if provider.configuration.get("fail_shipment_cancellation"):
            raise ShippingProviderError("shipment_cancellation_failed")
        return ShipmentCancellationResult(status="cancelled")

    def track_shipment(self, provider, shipment):
        status = provider.configuration.get("tracking_status", shipment.status)
        return ShipmentTrackingResult(
            status=status,
            occurred_at=timezone.now(),
            provider_event_id=(
                f"manual-{shipment.id}-{status}-{shipment.updated_at.timestamp()}"
            ),
            description="Manual provider tracking refresh.",
        )
