"""Seller-owned sales analytics. Traffic metrics remain null until instrumented."""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, F, OuterRef, Q, Subquery, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsSeller
from apps.inventory.models import Inventory
from apps.orders.models import OrderItem
from apps.products.models import Product, ProductImage
from apps.products.serializers import ProductImageSerializer
from apps.storefront.branding import get_branding


class AnalyticsQuery(serializers.Serializer):
    days = serializers.ChoiceField(choices=(7, 30, 90), default=30)
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False)
    search = serializers.CharField(
        max_length=100, required=False, default="", allow_blank=True
    )
    sort = serializers.ChoiceField(
        choices=("revenue", "orders", "name"), default="revenue"
    )
    page = serializers.IntegerField(min_value=1, default=1)


EXCLUDED = ("payment_pending", "payment_failed", "cancelled")


def sales_items(seller, currency, start, end):
    return (
        OrderItem.objects.filter(
            seller_order__seller=seller,
            seller_order__order__currency=currency,
            seller_order__order__placed_at__gte=start,
            seller_order__order__placed_at__lt=end,
        )
        .exclude(seller_order__status__in=EXCLUDED)
        .exclude(seller_order__order__status__in=EXCLUDED)
    )


def totals(items):
    data = items.aggregate(
        revenue=Sum("total"), orders=Count("seller_order__order", distinct=True)
    )
    return {
        "revenue": str(data["revenue"] or Decimal("0.00")),
        "orders": data["orders"],
        "views": None,
        "visitors": None,
        "add_to_carts": None,
        "conversion": None,
    }


def trend(items, start, days):
    groups = {
        row["day"]: row
        for row in items.order_by()
        .annotate(day=TruncDate("seller_order__order__placed_at"))
        .values("day")
        .annotate(
            revenue=Sum("total"), orders=Count("seller_order__order", distinct=True)
        )
    }
    return [
        {
            "date": (start.date() + timedelta(days=index)).isoformat(),
            "revenue": str(
                groups.get(start.date() + timedelta(days=index), {}).get(
                    "revenue", "0.00"
                )
            ),
            "orders": groups.get(start.date() + timedelta(days=index), {}).get(
                "orders", 0
            ),
            "views": None,
        }
        for index in range(days)
    ]


def product_rows(products, items):
    ids = [p.id for p in products]
    performance = {
        r["product"]: r
        for r in items.filter(product_id__in=ids)
        .order_by()
        .values("product")
        .annotate(
            revenue=Sum("total"), orders=Count("seller_order__order", distinct=True)
        )
    }
    stock = {
        r["variant__product"]: r["available"]
        for r in Inventory.objects.filter(
            variant__product_id__in=ids,
            warehouse__is_active=True,
            variant__is_active=True,
        )
        .order_by()
        .values("variant__product")
        .annotate(available=Sum(F("on_hand_quantity") - F("reserved_quantity")))
    }
    low = set(
        Inventory.objects.filter(
            variant__product_id__in=ids,
            warehouse__is_active=True,
            variant__is_active=True,
            on_hand_quantity__lte=F("reserved_quantity") + F("low_stock_threshold"),
        ).values_list("variant__product", flat=True)
    )
    images = {}
    serializer = ProductImageSerializer()
    first_image = (
        ProductImage.objects.filter(product_id=OuterRef("product_id"))
        .order_by("-is_primary", "sort_order", "id")
        .values("id")[:1]
    )
    for image in ProductImage.objects.filter(
        product_id__in=ids, id=Subquery(first_image)
    ).select_related("asset"):
        if image.product_id not in images:
            images[image.product_id] = serializer.get_image_url(image)
    return [
        {
            "id": str(p.id),
            "name": p.name,
            "status": p.status,
            "description": p.short_description,
            "image_url": images.get(p.id, ""),
            "stock": str(stock.get(p.id, 0)),
            "low_stock": p.id in low,
            "orders": performance.get(p.id, {}).get("orders", 0),
            "revenue": str(performance.get(p.id, {}).get("revenue", "0.00")),
            "views": None,
            "visitors": None,
            "add_to_carts": None,
            "conversion": None,
        }
        for p in products
    ]


class SellerAnalyticsView(APIView):
    permission_classes = (IsSeller,)

    def get(self, request, product_id=None):
        query = AnalyticsQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        days = int(params["days"])
        now = timezone.localtime()
        end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        start = end - timedelta(days=days)
        currency = params.get("currency") or get_branding().currency
        items = sales_items(request.user, currency, start, end)
        previous = sales_items(
            request.user, currency, start - timedelta(days=days), start
        )
        products = Product.objects.filter(seller=request.user)
        if product_id:
            product = get_object_or_404(products, pk=product_id)
            products = products.filter(pk=product.pk)
            items, previous = (
                items.filter(product=product),
                previous.filter(product=product),
            )
        products = products.filter(name__icontains=params["search"])
        count = products.count()
        matching = Q(order_items__in=items)
        products = products.annotate(
            sales=Sum("order_items__total", filter=matching),
            purchases=Count(
                "order_items__seller_order__order", filter=matching, distinct=True
            ),
        )
        ordering = {
            "revenue": F("sales").desc(nulls_last=True),
            "orders": F("purchases").desc(nulls_last=True),
            "name": "name",
        }
        offset = (params["page"] - 1) * 20
        rows = product_rows(
            list(
                products.order_by(ordering[params["sort"]], "id")[offset : offset + 20]
            ),
            items,
        )
        summary, prior = totals(items), totals(previous)
        prior_revenue = Decimal(prior["revenue"])
        change = (
            (Decimal(summary["revenue"]) - prior_revenue) / prior_revenue * 100
            if prior_revenue
            else None
        )
        return Response(
            {
                "status": "success",
                "data": {
                    "days": days,
                    "currency": currency,
                    "start": start.date().isoformat(),
                    "end": (end.date() - timedelta(days=1)).isoformat(),
                    "summary": summary,
                    "previous": prior,
                    "revenue_change_percent": str(round(change, 1))
                    if change is not None
                    else None,
                    "trend": trend(items, start, days),
                    "products": rows,
                    "count": count,
                    "page": params["page"],
                    "has_next": offset + 20 < count,
                    "traffic_available": False,
                    "revenue_basis": (
                        "Gross item sales including tax, excluding shipping, "
                        "before refunds. "
                        "Cancelled and unpaid orders are excluded."
                    ),
                },
            }
        )
