from django.db.models import Count, DecimalField, F, Min, Q, Sum
from django.db.models.functions import Coalesce
from django_filters import rest_framework as filters
from rest_framework.filters import OrderingFilter, SearchFilter

from apps.catalogue.models import Category

from .models import Product
from .services.search import assisted_terms, search_condition


def active_category_descendant_ids(category):
    descendant_ids = {category.id}
    frontier = {category.id}
    while frontier:
        children = set(
            Category.objects.filter(
                parent_id__in=frontier,
                is_active=True,
            ).values_list("id", flat=True)
        )
        frontier = children - descendant_ids
        descendant_ids.update(children)
    return descendant_ids


class StableProductOrderingFilter(OrderingFilter):
    def get_ordering(self, request, queryset, view):
        ordering = list(super().get_ordering(request, queryset, view) or ())
        if not any(field.lstrip("-") == "id" for field in ordering):
            ordering.append("id")
        return ordering


class AssistedProductSearchFilter(SearchFilter):
    def filter_queryset(self, request, queryset, view):
        query = request.query_params.get(self.search_param, "")
        terms = assisted_terms(query)
        if not terms:
            return queryset
        return queryset.filter(search_condition(view.search_fields, terms)).distinct()


class PublicProductFilter(filters.FilterSet):
    category = filters.CharFilter(method="filter_category")
    brand = filters.CharFilter(field_name="brand__slug", lookup_expr="iexact")
    min_price = filters.NumberFilter(method="filter_min_price")
    max_price = filters.NumberFilter(method="filter_max_price")
    in_stock = filters.BooleanFilter(method="filter_in_stock")

    class Meta:
        model = Product
        fields = ("category", "brand", "min_price", "max_price", "in_stock")

    def filter_category(self, queryset, name, value):
        category = Category.objects.filter(slug__iexact=value, is_active=True).first()
        if category is None:
            return queryset.none()
        return queryset.filter(category_id__in=active_category_descendant_ids(category))

    def filter_min_price(self, queryset, name, value):
        return queryset.annotate(
            storefront_min_price=Min(
                "variants__selling_price",
                filter=Q(variants__is_active=True),
            )
        ).filter(storefront_min_price__gte=value)

    def filter_max_price(self, queryset, name, value):
        return queryset.annotate(
            storefront_min_price=Min(
                "variants__selling_price",
                filter=Q(variants__is_active=True),
            )
        ).filter(storefront_min_price__lte=value)

    def filter_in_stock(self, queryset, name, value):
        available = Coalesce(
            Sum(
                F("variants__inventory_balances__on_hand_quantity")
                - F("variants__inventory_balances__reserved_quantity"),
                filter=Q(
                    variants__is_active=True,
                    variants__inventory_balances__warehouse__is_active=True,
                ),
            ),
            0,
            output_field=DecimalField(max_digits=15, decimal_places=3),
        )
        backorder = Q(
            variants__is_active=True,
            variants__inventory_balances__warehouse__is_active=True,
            variants__inventory_balances__allow_backorder=True,
        )
        # Keep both sides of the OR aggregate-based. Mixing a SUM with joined
        # row predicates moves ungrouped aliases into HAVING on MySQL.
        queryset = queryset.annotate(
            storefront_available=available,
            storefront_backorders=Count(
                "variants__inventory_balances", filter=backorder
            ),
        )
        if value:
            return queryset.filter(
                Q(storefront_available__gt=0) | Q(storefront_backorders__gt=0)
            ).distinct()
        return queryset.filter(
            storefront_available__lte=0, storefront_backorders=0
        ).distinct()

    @property
    def qs(self):
        queryset = super().qs
        for parameter, raw_values in self.data.items():
            if not parameter.startswith("attr_") or not raw_values:
                continue
            code = parameter.removeprefix("attr_")
            values = [
                value.strip() for value in str(raw_values).split(",") if value.strip()
            ]
            if not values:
                continue
            filterable_assignment = Q(
                category__attribute_assignments__is_filterable=True,
                category__attribute_assignments__attribute__code__iexact=code,
            )
            matching_value = (
                Q(
                    specifications__attribute__code__iexact=code,
                    specifications__attribute_value__value__in=values,
                )
                | Q(
                    specifications__attribute__code__iexact=code,
                    specifications__value__in=values,
                )
                | Q(
                    variants__attribute_assignments__attribute__code__iexact=code,
                    variants__attribute_assignments__attribute_value__value__in=values,
                    variants__is_active=True,
                )
            )
            queryset = queryset.filter(filterable_assignment & matching_value)
        return queryset.distinct()
