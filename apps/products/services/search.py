from datetime import timedelta
from difflib import get_close_matches
from functools import reduce
from operator import or_

from django.db.models import Count, Q
from django.utils import timezone

from apps.catalogue.models import Brand, Category

from ..models import Product, SearchQueryEvent, SearchSynonym


def normalize_query(value):
    return " ".join(str(value or "").split())[:160]


def synonym_terms(query):
    normalized = normalize_query(query)
    folded = normalized.casefold()
    if not folded:
        return []
    for group in SearchSynonym.objects.filter(is_active=True):
        terms = [group.phrase, *group.alternatives]
        if folded in {term.casefold() for term in terms}:
            return list(dict.fromkeys([normalized, *terms]))
    return [normalized]


def correction_candidates():
    candidates = list(
        Product.objects.filter(status=Product.Status.APPROVED).values_list(
            "name", flat=True
        )[:250]
    )
    candidates.extend(
        Brand.objects.filter(is_active=True).values_list("name", flat=True)[:100]
    )
    candidates.extend(
        Category.objects.filter(is_active=True).values_list("name", flat=True)[:100]
    )
    for group in SearchSynonym.objects.filter(is_active=True):
        candidates.extend([group.phrase, *group.alternatives])
    return list(dict.fromkeys(candidates))


def corrected_query(query):
    normalized = normalize_query(query)
    if len(normalized) < 3:
        return ""
    candidates = correction_candidates()
    if normalized.casefold() in {candidate.casefold() for candidate in candidates}:
        return ""
    folded_to_original = {candidate.casefold(): candidate for candidate in candidates}
    match = get_close_matches(
        normalized.casefold(),
        list(folded_to_original),
        n=1,
        cutoff=0.62,
    )
    return folded_to_original[match[0]] if match else ""


def assisted_terms(query):
    terms = synonym_terms(query)
    correction = corrected_query(query)
    if correction:
        terms.extend(synonym_terms(correction))
    return list(dict.fromkeys(terms))


def search_condition(fields, terms):
    lookups = []
    for term in terms:
        for field in fields:
            lookups.append(Q(**{f"{field}__icontains": term}))
    return reduce(or_, lookups, Q(pk__in=[]))


def search_assistance(query):
    normalized = normalize_query(query)
    correction = corrected_query(normalized)
    terms = assisted_terms(normalized) if normalized else []
    suggestions = []
    if terms:
        suggestions = list(
            Product.objects.filter(status=Product.Status.APPROVED)
            .filter(
                search_condition(
                    (
                        "name",
                        "search_keywords",
                        "brand__name",
                        "category__name",
                    ),
                    terms,
                )
            )
            .order_by("name")
            .values_list("name", flat=True)
            .distinct()[:8]
        )
    since = timezone.now() - timedelta(days=30)
    trending = list(
        SearchQueryEvent.objects.filter(created_at__gte=since, results_count__gt=0)
        .values("query")
        .annotate(searches=Count("id"))
        .order_by("-searches", "query")[:8]
    )
    return {
        "query": normalized,
        "corrected_query": correction,
        "synonyms": [term for term in synonym_terms(normalized)[1:]],
        "suggestions": suggestions,
        "trending": trending,
    }
