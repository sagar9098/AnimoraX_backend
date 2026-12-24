import time
import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.shipping.models import (
    ShippingPlatformSettings,
    ShippingProvider,
    ShippingProviderAttempt,
    ShippingProviderRule,
    ShippingQuote,
)
from apps.shipping.providers.base import ShippingRequest
from apps.shipping.providers.registry import registry

from .accounts import bind_account
from .packages import package_snapshot


class NoShippingProviderAvailable(Exception):
    pass


def _normalized_destination(destination):
    required = ("country_code", "state", "city", "postal_code")
    normalized = {key: str(destination.get(key, "")).strip() for key in required}
    if not normalized["country_code"] or not normalized["postal_code"]:
        raise ValueError("Destination country_code and postal_code are required.")
    normalized["country_code"] = normalized["country_code"].upper()
    for key in ("state", "city", "postal_code"):
        normalized[key] = normalized[key].casefold()
    for key in (
        "recipient_name",
        "address_line_1",
        "address_line_2",
        "mobile_number",
        "email",
    ):
        if key in destination:
            normalized[key] = str(destination[key]).strip()
    return normalized


def _candidate_providers(request):
    # Rules store casefolded, trimmed values; match them the same way on every
    # database collation and tolerate addresses without a city/state.
    destination = {
        key: str(request.destination.get(key) or "").strip().casefold()
        for key in ("country_code", "state", "city", "postal_code")
    }
    ordered = []

    def add_rules(scope, **filters):
        rules = (
            ShippingProviderRule.objects.filter(
                scope=scope,
                is_active=True,
                is_default=True,
                provider__is_active=True,
                **filters,
            )
            .select_related("provider")
            .order_by("priority", "provider__priority")
        )
        for rule in rules:
            ordered.append((rule.provider, f"{scope}_default"))

    add_rules(
        ShippingProviderRule.Scope.POSTAL_CODE,
        location_value=destination["postal_code"],
    )
    add_rules(
        ShippingProviderRule.Scope.CITY,
        location_value=destination["city"],
    )
    add_rules(
        ShippingProviderRule.Scope.STATE,
        location_value=destination["state"],
    )
    add_rules(
        ShippingProviderRule.Scope.COUNTRY,
        location_value=destination["country_code"],
    )
    add_rules(
        ShippingProviderRule.Scope.WAREHOUSE,
        warehouse=request.warehouse,
    )
    add_rules(
        ShippingProviderRule.Scope.SELLER,
        seller=request.warehouse.seller,
    )
    for provider in ShippingProvider.objects.filter(
        is_active=True,
        is_global_default=True,
    ):
        ordered.append((provider, "global_default"))
    for provider in ShippingProvider.objects.filter(
        is_active=True,
        fallback_enabled=True,
    ).order_by("priority", "id"):
        ordered.append((provider, "priority_fallback"))

    seen = set()
    candidates = [
        (provider, reason)
        for provider, reason in ordered
        if not (provider.id in seen or seen.add(provider.id))
    ]
    resolved = []
    for provider, reason in candidates:
        try:
            resolved.append(
                (bind_account(provider, request.warehouse.seller_id), reason)
            )
        except Exception as error:
            if getattr(error, "code", "") != "shipping_account_unavailable":
                raise
    return resolved


def _record_health(provider, health, error_code):
    """Persist health only when it changes.

    Quotes run inside the checkout transaction; rewriting the provider row on
    every quote would hold its row lock across the remaining carrier HTTP calls
    and serialise concurrent checkouts.
    """
    if (
        provider.health_status == health
        and provider.last_health_error_code == error_code
    ):
        return
    provider.health_status = health
    provider.last_health_checked_at = timezone.now()
    provider.last_health_error_code = error_code
    ShippingProvider.objects.filter(pk=provider.pk).update(
        health_status=health,
        last_health_checked_at=provider.last_health_checked_at,
        last_health_error_code=error_code,
        updated_at=provider.last_health_checked_at,
    )


def _capability_error(provider, request):
    # Enforce configured service areas for HTTP carriers as well as manual ones.
    areas = provider.service_areas.filter(is_active=True)
    if areas.exists():
        matching = areas.filter(
            country_code__iexact=request.destination.get("country_code", "")
        )
        if not any(
            all(
                not getattr(area, key)
                or getattr(area, key).casefold()
                == request.destination.get(key, "").casefold()
                for key in ("state", "city", "postal_code")
            )
            and request.weight >= area.minimum_weight
            and (area.maximum_weight is None or request.weight <= area.maximum_weight)
            and (not request.cod or area.supports_cod)
            and (not request.reverse or area.supports_reverse_pickup)
            for area in matching
        ):
            return "outside_service_area"
    if request.cod and not provider.supports_cod:
        return "cod_unsupported"
    if request.reverse and not provider.supports_reverse_pickup:
        return "reverse_unsupported"
    limits = (
        ("weight", request.weight, provider.maximum_weight),
        ("length", request.length, provider.maximum_length),
        ("width", request.width, provider.maximum_width),
        ("height", request.height, provider.maximum_height),
    )
    for name, value, maximum in limits:
        if value is not None and maximum is not None and value > maximum:
            return f"{name}_limit_exceeded"
    return ""


def _attempt(
    *,
    request_id,
    provider,
    request,
    outcome,
    duration_ms,
    reason,
    error_code="",
    result=None,
):
    return ShippingProviderAttempt.objects.create(
        request_id=request_id,
        provider=provider,
        warehouse=request.warehouse,
        seller=request.warehouse.seller,
        kind=ShippingProviderAttempt.Kind.RATE,
        outcome=outcome,
        destination=request.destination,
        requested_capabilities={
            "cod": request.cod,
            "reverse": request.reverse,
            "weight": str(request.weight),
        },
        rate=result.rate if result else None,
        currency=result.currency if result else "",
        estimated_days=result.estimated_days if result else None,
        safe_error_code=error_code,
        selection_reason=reason,
        duration_ms=duration_ms,
    )


def select_shipping_quote(
    *,
    warehouse,
    destination,
    weight,
    length=None,
    width=None,
    height=None,
    declared_value=0,
    cod=False,
    reverse=False,
    adapter_registry=registry,
    currency=None,
    provider_id=None,
    service_code="",
    items=(),
):
    request = ShippingRequest(
        service_code=service_code,
        currency=currency or "INR",
        warehouse=warehouse,
        destination=_normalized_destination(destination),
        weight=Decimal(weight),
        length=Decimal(length) if length is not None else None,
        width=Decimal(width) if width is not None else None,
        height=Decimal(height) if height is not None else None,
        declared_value=Decimal(declared_value),
        cod=cod,
        reverse=reverse,
        items=tuple(items),
    )
    request_id = uuid.uuid4()
    platform_settings = ShippingPlatformSettings.objects.filter(singleton_key=1).first()
    strategy = (
        platform_settings.fallback_strategy
        if platform_settings
        else ShippingPlatformSettings.Strategy.PRIORITY
    )
    quote_ttl = platform_settings.quote_ttl_minutes if platform_settings else 15
    serviceable_fallbacks = []

    def create_quote(provider, reason, result):
        return ShippingQuote.objects.create(
            service_code=request.service_code,
            account=getattr(provider, "shipping_account", None),
            package_snapshot=package_snapshot(
                request.weight, request.length, request.width, request.height
            ),
            request_id=request_id,
            provider=provider,
            warehouse=warehouse,
            seller=warehouse.seller,
            destination=request.destination,
            rate=result.rate,
            currency=result.currency,
            estimated_days=result.estimated_days,
            supports_cod=result.supports_cod,
            selection_reason=reason,
            expires_at=timezone.now() + timedelta(minutes=quote_ttl),
        )

    with transaction.atomic():
        for provider, reason in _candidate_providers(request):
            if provider_id is not None and str(provider.id) != str(provider_id):
                continue
            started = time.monotonic()
            capability_error = _capability_error(provider, request)
            if capability_error:
                _attempt(
                    request_id=request_id,
                    provider=provider,
                    request=request,
                    outcome=ShippingProviderAttempt.Outcome.UNSUPPORTED,
                    duration_ms=0,
                    reason=reason,
                    error_code=capability_error,
                )
                continue
            try:
                adapter = adapter_registry.get(provider.adapter_code)
                if adapter.check_health(provider) is False:
                    _record_health(
                        provider, ShippingProvider.Health.DOWN, "health_check_failed"
                    )
                    _attempt(
                        request_id=request_id,
                        provider=provider,
                        request=request,
                        outcome=ShippingProviderAttempt.Outcome.UNHEALTHY,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        reason=reason,
                        error_code="health_check_failed",
                    )
                    continue
                result = adapter.get_rate(provider, request)
                _record_health(provider, ShippingProvider.Health.HEALTHY, "")
            except Exception as error:
                error_code = getattr(error, "code", "provider_error")
                _attempt(
                    request_id=request_id,
                    provider=provider,
                    request=request,
                    outcome=ShippingProviderAttempt.Outcome.ERROR,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    reason=reason,
                    error_code=error_code,
                )
                continue
            duration_ms = int((time.monotonic() - started) * 1000)
            if not result.serviceable:
                _attempt(
                    request_id=request_id,
                    provider=provider,
                    request=request,
                    outcome=ShippingProviderAttempt.Outcome.NOT_SERVICEABLE,
                    duration_ms=duration_ms,
                    reason=reason,
                    error_code=result.error_code or "not_serviceable",
                    result=result,
                )
                continue
            if (
                result.rate is None
                or not result.rate.is_finite()
                or result.rate < 0
                or (currency and result.currency.upper() != currency.upper())
            ):
                _attempt(
                    request_id=request_id,
                    provider=provider,
                    request=request,
                    outcome=ShippingProviderAttempt.Outcome.ERROR,
                    duration_ms=duration_ms,
                    reason=reason,
                    error_code="invalid_rate",
                )
                continue
            if (
                reason == "priority_fallback"
                and strategy != ShippingPlatformSettings.Strategy.PRIORITY
            ):
                serviceable_fallbacks.append((provider, reason, result, duration_ms))
                continue
            _attempt(
                request_id=request_id,
                provider=provider,
                request=request,
                outcome=ShippingProviderAttempt.Outcome.SELECTED,
                duration_ms=duration_ms,
                reason=reason,
                result=result,
            )
            return create_quote(provider, reason, result)
        if serviceable_fallbacks:
            if strategy == ShippingPlatformSettings.Strategy.LOWEST_RATE:
                selected = min(serviceable_fallbacks, key=lambda row: row[2].rate)
            else:
                selected = min(
                    serviceable_fallbacks,
                    key=lambda row: (
                        row[2].estimated_days
                        if row[2].estimated_days is not None
                        else 65535
                    ),
                )
            for provider, reason, result, duration_ms in serviceable_fallbacks:
                _attempt(
                    request_id=request_id,
                    provider=provider,
                    request=request,
                    outcome=(
                        ShippingProviderAttempt.Outcome.SELECTED
                        if provider.id == selected[0].id
                        else ShippingProviderAttempt.Outcome.AVAILABLE
                    ),
                    duration_ms=duration_ms,
                    reason=f"{reason}:{strategy}",
                    result=result,
                )
            return create_quote(
                selected[0],
                f"{selected[1]}:{strategy}",
                selected[2],
            )
    raise NoShippingProviderAvailable(
        "No configured shipping provider can serve this shipment."
    )
