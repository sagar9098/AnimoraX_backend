"""Shared native-carrier transport and durable booking progress (no secrets)."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from django.db import transaction

from apps.common.outbound import urlopen

from .base import ShippingProviderError


def request_json(method, url, payload=None, headers=None):
    if method == "GET" and payload:
        url += "?" + urlencode(payload)
    body = None if method == "GET" or payload is None else json.dumps(payload).encode()
    request = Request(
        url,
        data=body,
        method=method,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            **(headers or {}),
        },
    )
    try:
        with urlopen(request, timeout=20) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ShippingProviderError("invalid_response")
            status = response.status
        result = json.loads(raw) if raw else {}
        if not isinstance(result, dict):
            raise ValueError
        return status, result
    except HTTPError as error:
        raise ShippingProviderError(f"http_{error.code}") from None
    except (URLError, TimeoutError, OSError):
        raise ShippingProviderError("network_error") from None
    except (ValueError, UnicodeError):
        raise ShippingProviderError("invalid_response") from None


class BookingJournal:
    """Preserve external side effects before AWB/label/pickup steps can fail."""

    def __init__(self, shipment_id, provider, reverse=False):
        from apps.returns.models import ReversePickup
        from apps.shipping.models import Shipment

        self.shipment_id = shipment_id
        self.provider = provider
        self.model = ReversePickup if reverse else Shipment
        snapshot = self.model.objects.get(pk=shipment_id).provider_snapshot
        self.data = snapshot.get("native_booking", {})
        if self.data and self.data.get("provider") != str(provider.pk):
            raise ShippingProviderError("existing_booking_requires_reconciliation")

    def save(self, **values):
        with transaction.atomic():
            shipment = self.model.objects.select_for_update().get(pk=self.shipment_id)
            data = shipment.provider_snapshot.get("native_booking", {})
            if data and data.get("provider") != str(self.provider.pk):
                raise ShippingProviderError("existing_booking_requires_reconciliation")
            self.data = {**data, "provider": str(self.provider.pk), **values}
            shipment.provider_snapshot = {
                **shipment.provider_snapshot,
                "native_booking": self.data,
            }
            shipment.save(update_fields=["provider_snapshot", "updated_at"])
