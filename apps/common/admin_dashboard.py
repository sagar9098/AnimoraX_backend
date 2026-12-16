"""Read-only marketplace analytics and order browsing for administrators."""

from datetime import datetime, time, timedelta
from datetime import timezone as datetime_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import IsAdmin
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers
from apps.engagement.models import SupportTicket
from apps.orders.models import Order, OrderStatus
from apps.orders.serializers import OrderSerializer
from apps.products.models import Product
from apps.returns.models import ReturnRequest
from apps.storefront.currency import get_store_currency


class DashboardParameters(serializers.Serializer):
    days = serializers.ChoiceField(choices=(7, 30), default=7)


def orders_queryset():
    return Order.objects.select_related("user").prefetch_related(
        "seller_orders__items__product__images"
    )


def order_row(order):
    groups = list(order.seller_orders.all())
    items = [item for group in groups for item in group.items.all()]
    first = items[0] if items else None
    image = None
    if first and first.product_id:
        images = list(first.product.images.all())
        image = next(
            (image for image in images if image.is_primary),
            images[0] if images else None,
        )
    image_url = (
        (
            f"/api/backend/uploads/{image.asset_id}/download/"
            if image.asset_id
            else image.image_url
        )
        if image
        else ""
    )
    return {
        "id": str(order.id),
        "number": order.order_number,
        "product": first.product_snapshot.get("name", "Product") if first else "Order",
        "product_id": str(first.product_id) if first and first.product_id else None,
        "image": image_url,
        "item_count": len(items),
        "customer": order.user.get_full_name()
        or order.address_snapshot.get("recipient_name")
        or order.user.email,
        "email": order.user.email,
        "total": str(order.grand_total),
        "currency": order.currency,
        "payment_method": order.payment_method,
        "status": order.status,
        "placed_at": order.placed_at.isoformat(),
        "booking_source": order.booking_source,
    }


class AdminDashboardView(APIView):
    permission_classes = (IsAdmin,)
    serializer_class = DashboardParameters

    def get(self, request):
        parameters = self.serializer_class(data=request.query_params)
        parameters.is_valid(raise_exception=True)
        days = int(parameters.validated_data["days"])
        local_timezone = ZoneInfo("Asia/Kolkata")
        today = timezone.localdate(timezone.now(), local_timezone)
        first_day = today - timedelta(days=days - 1)
        previous_day = first_day - timedelta(days=days)
        start = timezone.make_aware(
            datetime.combine(first_day, time.min), local_timezone
        )
        previous_start = timezone.make_aware(
            datetime.combine(previous_day, time.min), local_timezone
        )
        end = timezone.make_aware(
            datetime.combine(today + timedelta(days=1), time.min), local_timezone
        )
        orders = Order.objects.all()
        current = orders.filter(placed_at__gte=start, placed_at__lt=end)
        previous = orders.filter(placed_at__gte=previous_start, placed_at__lt=start)
        excluded = (
            OrderStatus.CANCELLED,
            OrderStatus.REFUNDED,
            OrderStatus.PAYMENT_FAILED,
            OrderStatus.PAYMENT_PENDING,
            OrderStatus.PENDING,
        )
        currency = get_store_currency()
        sales = orders.filter(currency=currency).exclude(status__in=excluded)

        def amount(queryset):
            return queryset.aggregate(value=Sum("grand_total"))["value"] or Decimal("0")

        daily = {
            row["date"]: row
            for row in sales.filter(placed_at__gte=previous_start, placed_at__lt=end)
            # India has a fixed UTC offset. Numeric offsets also work on MySQL
            # installations where named timezone tables have not been loaded.
            .annotate(
                date=TruncDate(
                    "placed_at",
                    tzinfo=datetime_timezone(timedelta(minutes=330), name="+05:30"),
                )
            )
            .values("date")
            .annotate(value=Sum("grand_total"), count=Count("id"))
        }
        series = []
        for index in range(days):
            day = first_day + timedelta(days=index)
            old_day = previous_day + timedelta(days=index)
            series.append(
                {
                    "date": day.isoformat(),
                    "current": str(daily.get(day, {}).get("value", 0)),
                    "previous": str(daily.get(old_day, {}).get("value", 0)),
                }
            )
        statuses = dict(
            orders.values("status")
            .annotate(count=Count("id"))
            .values_list("status", "count")
        )
        customers = User.objects.filter(groups__name="customer").distinct()
        products = Product.objects.filter(status=Product.Status.APPROVED)
        fulfilment = [
            {
                "label": "Delivered",
                "count": statuses.get(OrderStatus.DELIVERED, 0),
                "color": "#4d5cf5",
            },
            {
                "label": "In progress",
                "count": sum(
                    value
                    for status, value in statuses.items()
                    if status
                    not in {
                        OrderStatus.DELIVERED,
                        *excluded,
                        OrderStatus.RETURN_REQUESTED,
                        OrderStatus.RETURN_APPROVED,
                        OrderStatus.PARTIALLY_REFUNDED,
                    }
                ),
                "color": "#2cbd94",
            },
            {
                "label": "Awaiting payment",
                "count": sum(
                    statuses.get(status, 0)
                    for status in (OrderStatus.PENDING, OrderStatus.PAYMENT_PENDING)
                ),
                "color": "#efbc45",
            },
            {
                "label": "Returns & exceptions",
                "count": sum(
                    statuses.get(status, 0)
                    for status in (
                        *excluded,
                        OrderStatus.RETURN_REQUESTED,
                        OrderStatus.RETURN_APPROVED,
                        OrderStatus.PARTIALLY_REFUNDED,
                    )
                    if status not in {OrderStatus.PENDING, OrderStatus.PAYMENT_PENDING}
                ),
                "color": "#c8cfde",
            },
        ]
        response = Response(
            {
                "status": "success",
                "data": {
                    "days": days,
                    "currency": currency,
                    "generated_at": timezone.now().isoformat(),
                    "metrics": {
                        "orders": {
                            "total": orders.count(),
                            "current": current.count(),
                            "previous": previous.count(),
                        },
                        "customers": {
                            "total": customers.count(),
                            "current": customers.filter(
                                date_joined__gte=start, date_joined__lt=end
                            ).count(),
                            "previous": customers.filter(
                                date_joined__gte=previous_start, date_joined__lt=start
                            ).count(),
                        },
                        "products": {
                            "total": products.count(),
                            "current": products.filter(
                                created_at__gte=start, created_at__lt=end
                            ).count(),
                            "previous": products.filter(
                                created_at__gte=previous_start, created_at__lt=start
                            ).count(),
                        },
                        "sales": {
                            "total": str(amount(sales)),
                            "current": str(
                                amount(
                                    sales.filter(
                                        placed_at__gte=start, placed_at__lt=end
                                    )
                                )
                            ),
                            "previous": str(
                                amount(
                                    sales.filter(
                                        placed_at__gte=previous_start,
                                        placed_at__lt=start,
                                    )
                                )
                            ),
                        },
                    },
                    "revenue": series,
                    "fulfilment": fulfilment,
                    "recent_orders": [
                        order_row(order) for order in orders_queryset()[:8]
                    ],
                    "attention": {
                        "products": Product.objects.filter(status="pending").count(),
                        "returns": ReturnRequest.objects.exclude(
                            status__in=("refunded", "replaced", "rejected", "cancelled")
                        ).count(),
                        "support": SupportTicket.objects.exclude(
                            status__in=("resolved", "closed")
                        ).count(),
                    },
                },
            }
        )
        response["Cache-Control"] = "private, no-store"
        return response


class AdminOrderListView(APIView):
    permission_classes = (IsAdmin,)

    @extend_schema(
        operation_id="admin_orders_list",
        parameters=[
            OpenApiParameter("status", str, enum=OrderStatus.values),
            OpenApiParameter(
                "search", str, description="Search order numbers and customer emails."
            ),
            OpenApiParameter("page", int),
            OpenApiParameter(
                "page_size", int, description="Up to 100 results per page."
            ),
        ],
        responses=OpenApiTypes.OBJECT,
        description="List orders with customer, seller, and product summaries.",
    )
    def get(self, request):
        orders = orders_queryset()
        status = request.query_params.get("status")
        if status:
            orders = orders.filter(status=status)
        search = request.query_params.get("search", "").strip()
        if search:
            from django.db.models import Q

            orders = orders.filter(
                Q(order_number__icontains=search) | Q(user__email__icontains=search)
            )
        pagination = CataloguePageNumberPagination()
        page = pagination.paginate_queryset(orders, request, view=self)
        return pagination.get_paginated_response([order_row(order) for order in page])


class AdminOrderDetailView(APIView):
    permission_classes = (IsAdmin,)

    @extend_schema(
        operation_id="admin_orders_detail",
        responses=OpenApiTypes.OBJECT,
        description="Read an order with its packages and items.",
    )
    def get(self, request, pk):
        order = get_object_or_404(orders_queryset(), pk=pk)
        return Response({"status": "success", "data": OrderSerializer(order).data})
