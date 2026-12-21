from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.orders.models import Order

FILTER_KEYS = {
    "category_slugs",
    "cities",
    "min_spend",
    "max_spend",
    "inactive_days",
    "joined_days",
}


def validate_segment_filters(value):
    if not isinstance(value, dict) or set(value) - FILTER_KEYS:
        raise ValidationError("Unsupported customer filters.")
    for key in ("category_slugs", "cities"):
        if key in value and (
            not isinstance(value[key], list)
            or len(value[key]) > 100
            or any(
                not isinstance(x, str) or not x.strip() or len(x) > 100
                for x in value[key]
            )
        ):
            raise ValidationError(f"{key} must contain up to 100 non-empty strings.")
    for key in ("min_spend", "max_spend"):
        if key in value:
            try:
                amount = Decimal(str(value[key]))
                if not amount.is_finite() or amount < 0:
                    raise ValueError
            except (ValueError, InvalidOperation):
                raise ValidationError(f"Invalid {key}.") from None
    if (
        "min_spend" in value
        and "max_spend" in value
        and Decimal(str(value["min_spend"])) > Decimal(str(value["max_spend"]))
    ):
        raise ValidationError("Minimum spend exceeds maximum spend.")
    for key in ("inactive_days", "joined_days"):
        if key in value and (
            type(value[key]) is not int or not 1 <= value[key] <= 3650
        ):
            raise ValidationError(f"{key} must be between 1 and 3650 days.")
    return value


def segment_users(filters):
    validate_segment_filters(filters)
    users = User.objects.filter(
        is_active=True, deleted_at__isnull=True, groups__name="customer"
    )
    from apps.storefront.currency import get_store_currency

    orders = Order.objects.filter(currency=get_store_currency()).exclude(
        status__in=("cancelled", "refunded", "payment_pending", "payment_failed")
    )
    if filters.get("category_slugs"):
        users = users.filter(
            pk__in=orders.filter(
                seller_orders__items__product__category__slug__in=filters[
                    "category_slugs"
                ]
            ).values("user_id")
        )
    if filters.get("cities"):
        matching = Q()
        for city in filters["cities"]:
            matching |= Q(address_snapshot__city__iexact=city)
        users = users.filter(pk__in=orders.filter(matching).values("user_id"))
    if "min_spend" in filters or "max_spend" in filters:
        totals = orders.values("user_id").annotate(spend=Sum("grand_total"))
        if "min_spend" in filters:
            totals = totals.filter(spend__gte=Decimal(str(filters["min_spend"])))
        if "max_spend" in filters:
            totals = totals.filter(spend__lte=Decimal(str(filters["max_spend"])))
        users = users.filter(pk__in=totals.values("user_id"))
    if filters.get("inactive_days"):
        cutoff = timezone.now() - timedelta(days=filters["inactive_days"])
        users = users.filter(
            Q(last_login__lt=cutoff)
            | Q(last_login__isnull=True, date_joined__lt=cutoff)
        )
    if filters.get("joined_days"):
        users = users.filter(
            date_joined__gte=timezone.now() - timedelta(days=filters["joined_days"])
        )
    return users.distinct()


def campaign_users(broadcast):
    users = User.objects.filter(
        is_active=True,
        deleted_at__isnull=True,
        groups__name="customer" if broadcast.audience == "customers" else "seller",
    )
    if broadcast.seller_id:
        if not User.objects.filter(
            pk=broadcast.seller_id, is_active=True, deleted_at__isnull=True
        ).exists():
            return users.none()
        from .seller_campaigns import seller_customers

        users = users.filter(
            pk__in=seller_customers(
                broadcast.seller_id, broadcast.seller_filters
            ).values("pk")
        )
    if broadcast.recipient_ids:
        users = users.filter(pk__in=broadcast.recipient_ids)
    segments = list(broadcast.segments.all())
    if segments:
        matching = Q(pk__in=[])
        for segment in segments:
            if segment.is_active:
                matching |= Q(pk__in=segment_users(segment.filters).values("pk"))
        users = users.filter(matching)
    return users.distinct()
