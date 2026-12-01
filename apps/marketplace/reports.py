import csv

from django.db.models import Count, Max, Sum
from django.http import HttpResponse
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read
from apps.finance.models import SellerLedgerEntry
from apps.inventory.models import Inventory
from apps.orders.models import OrderItem, SellerOrder

from .api import EnvelopeMixin


class ReportFilterSerializer(serializers.Serializer):
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False)
    kind = serializers.ChoiceField(
        choices=(
            "sales",
            "products",
            "stock",
            "earnings",
            "expenses",
            "wishlist",
            "tax",
            "customers",
        ),
        default="sales",
    )
    output = serializers.ChoiceField(choices=("json", "csv"), default="json")

    def validate(self, attrs):
        if attrs.get("start") and attrs.get("end") and attrs["end"] < attrs["start"]:
            raise serializers.ValidationError(
                "The end date must follow the start date."
            )
        return attrs


def safe_csv(value):
    text = str(value if value is not None else "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


@cached_read(get="reports")
class CommerceReportView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = ReportFilterSerializer

    def get(self, request):
        from apps.storefront.currency import get_store_currency

        serializer = self.get_serializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        currency = data.get("currency", get_store_currency())
        admin = IsAdmin().has_permission(request, self)
        seller_orders = SellerOrder.objects.filter(order__currency=currency)
        if not admin:
            seller_orders = seller_orders.filter(seller=request.user)
        if data.get("start"):
            seller_orders = seller_orders.filter(created_at__date__gte=data["start"])
        if data.get("end"):
            seller_orders = seller_orders.filter(created_at__date__lte=data["end"])
        kind = data["kind"]
        if kind == "sales":
            rows = list(
                seller_orders.values("status")
                .annotate(
                    orders=Count("id"),
                    merchandise=Sum("merchandise_subtotal"),
                    discount=Sum("discount_total"),
                    tax=Sum("tax_total"),
                    shipping=Sum("shipping_total"),
                    total=Sum("grand_total"),
                )
                .order_by("status")
            )
        elif kind == "products":
            rows = list(
                OrderItem.objects.filter(seller_order__in=seller_orders)
                .values("product_id", "product_snapshot__name", "variant_snapshot__sku")
                .annotate(quantity=Sum("quantity"), revenue=Sum("total"))
                .order_by("-revenue")[:1000]
            )
        elif kind == "stock":
            qs = Inventory.objects.select_related("warehouse", "variant__product")
            if not admin:
                qs = qs.filter(warehouse__seller=request.user)
            rows = [
                {
                    "warehouse": item.warehouse.name,
                    "product": item.variant.product.name,
                    "sku": item.variant.sku,
                    "on_hand": item.on_hand_quantity,
                    "reserved": item.reserved_quantity,
                    "available": item.available_quantity,
                    "low_stock": item.is_low_stock,
                }
                for item in qs.order_by("id")[:2000]
            ]
        elif kind == "customers":
            rows = list(
                seller_orders.values("order__user_id")
                .annotate(
                    orders=Count("order_id", distinct=True),
                    packages=Count("id"),
                    ordered_total=Sum("grand_total"),
                    last_order=Max("created_at"),
                )
                .order_by("-ordered_total")[:2000]
            )
        elif kind == "wishlist":
            from apps.storefront.models import WishlistItem

            qs = WishlistItem.objects.all()
            if not admin:
                qs = qs.filter(product__seller=request.user)
            if data.get("start"):
                qs = qs.filter(created_at__date__gte=data["start"])
            if data.get("end"):
                qs = qs.filter(created_at__date__lte=data["end"])
            rows = list(
                qs.values("product_id", "product__name")
                .annotate(customers=Count("wishlist__user_id", distinct=True))
                .order_by("-customers")[:2000]
            )
        elif kind == "tax":
            from apps.billing.models import Invoice

            qs = Invoice.objects.filter(currency=currency)
            if not admin:
                qs = qs.filter(seller=request.user)
            if data.get("start"):
                qs = qs.filter(issued_at__date__gte=data["start"])
            if data.get("end"):
                qs = qs.filter(issued_at__date__lte=data["end"])
            rows = list(
                qs.values("status", "supply_type")
                .annotate(
                    invoices=Count("id"),
                    taxable=Sum("taxable_total"),
                    cgst=Sum("cgst_total"),
                    sgst=Sum("sgst_total"),
                    igst=Sum("igst_total"),
                    tax=Sum("tax_total"),
                )
                .order_by("status", "supply_type")
            )
        elif kind == "expenses":
            from .models import CommerceExpense

            qs = CommerceExpense.objects.filter(currency=currency)
            if not admin:
                qs = qs.filter(owner=request.user)
            if data.get("start"):
                qs = qs.filter(incurred_on__gte=data["start"])
            if data.get("end"):
                qs = qs.filter(incurred_on__lte=data["end"])
            rows = list(
                qs.values("owner_id", "category")
                .annotate(entries=Count("id"), amount=Sum("amount"))
                .order_by("owner_id", "category")
            )
        else:
            qs = SellerLedgerEntry.objects.filter(currency=currency)
            if not admin:
                qs = qs.filter(seller=request.user)
            if data.get("start"):
                qs = qs.filter(occurred_at__date__gte=data["start"])
            if data.get("end"):
                qs = qs.filter(occurred_at__date__lte=data["end"])
            rows = list(
                qs.values("entry_type").annotate(
                    gross=Sum("gross_amount"),
                    tax=Sum("tax_amount"),
                    commission=Sum("commission_amount"),
                    net=Sum("net_amount"),
                )
            )
        if data["output"] == "csv":
            response = HttpResponse(content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = (
                f'attachment; filename="{kind}-report.csv"'
            )
            writer = csv.writer(response)
            writer.writerow(["currency", currency])
            if rows:
                writer.writerow(rows[0].keys())
                writer.writerows(
                    [[safe_csv(value) for value in row.values()] for row in rows]
                )
            return response
        return Response({"kind": kind, "currency": currency, "rows": rows})
