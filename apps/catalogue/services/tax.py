"""Resolve the tax rate for a product line from configurable tax rules."""

from datetime import date
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from ..models import TaxRule

ZERO = Decimal("0.00")


def _normalise(value):
    return (value or "").strip().casefold()


class TaxResolver:
    """Resolves rates for one destination, caching rules per tax category.

    One resolver is used per pricing run so a cart with many lines makes at
    most one rules query per tax category.
    """

    def __init__(self, destination=None, at=None):
        destination = destination or {}
        self.country = _normalise(destination.get("country_code"))
        self.state = _normalise(destination.get("state"))
        self.on = (at or timezone.now()).date()
        self._rules = {}

    def _rules_for(self, tax_category):
        if tax_category.pk not in self._rules:
            self._rules[tax_category.pk] = list(
                TaxRule.objects.filter(tax_category=tax_category, is_active=True)
                .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=self.on))
                .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=self.on))
            )
        return self._rules[tax_category.pk]

    def rate_for(self, tax_category):
        if tax_category is None or not tax_category.is_active:
            return ZERO
        best, best_score = None, -1
        for rule in self._rules_for(tax_category):
            country = _normalise(rule.country_code)
            state = _normalise(rule.state)
            if country and country != self.country:
                continue
            if state and state != self.state:
                continue
            # More specific location wins; newer windows break ties.
            score = (2 if state else 0) + (1 if country else 0)
            if score > best_score or (
                score == best_score
                and (rule.valid_from or date.min) > (best.valid_from or date.min)
            ):
                best, best_score = rule, score
        rate = best.rate if best is not None else tax_category.rate
        return Decimal(str(rate))


def is_intra_state(
    origin_state, destination_state, origin_country="IN", destination_country="IN"
):
    """Indian GST: same-state supply splits into CGST + SGST, otherwise IGST."""
    return (
        _normalise(origin_country) == _normalise(destination_country) == "in"
        and bool(_normalise(origin_state))
        and _normalise(origin_state) == _normalise(destination_state)
    )
