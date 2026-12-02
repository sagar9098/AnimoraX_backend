import csv
import io

from django.db.models import Count, Max, Q, Sum
from django.http import HttpResponse
from rest_framework.exceptions import PermissionDenied, ValidationError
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
            "wallet",
            "wallet_bonus",
            "loyalty",
            "refunds",
        ),
        default="sales",
    )
    output = serializers.ChoiceField(
        choices=("json", "csv", "xlsx", "pdf"), default="json"
    )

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

        from .policies import business_settings

        config = business_settings()
        if not config.reports_enabled:
            raise ValidationError(
                "Reports are currently disabled by the administrator."
            )
        serializer = self.get_serializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data["output"] != "json" and not config.report_exports_enabled:
            raise ValidationError(
                "Report downloads are currently disabled by the administrator."
            )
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
        if kind in {"wallet", "wallet_bonus", "loyalty", "refunds"}:
            rows = financial_report(
                request.user, admin, kind, currency, data, config.report_row_limit
            )
        elif kind == "sales":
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
        if len(rows) > config.report_row_limit:
            raise ValidationError(
                "This report exceeds the configured row limit. Narrow its filters."
            )
        if data["output"] in {"xlsx", "pdf"}:
            return report_document(kind, currency, rows, data["output"])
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


def report_dates(queryset, data, field):
    if data.get("start"):
        queryset = queryset.filter(**{f"{field}__date__gte": data["start"]})
    if data.get("end"):
        queryset = queryset.filter(**{f"{field}__date__lte": data["end"]})
    return queryset


def financial_report(user, admin, kind, currency, data, limit):
    from apps.payments.models import Refund

    from .models import WalletEntry, WalletTopUp

    if kind in {"wallet", "wallet_bonus", "loyalty"} and not admin:
        raise PermissionDenied(
            "Customer wallet and loyalty reports are restricted to administrators."
        )
    if kind == "wallet_bonus":
        qs = report_dates(
            WalletTopUp.objects.filter(currency=currency, status="captured"),
            data,
            "created_at",
        )
        rows = (
            qs.values("user_id", "provider__name")
            .annotate(
                topups=Count("id"),
                funded=Sum("amount"),
                bonus=Sum("bonus"),
            )
            .order_by("user_id", "provider__name")
        )
    elif kind in {"wallet", "loyalty"}:
        qs = report_dates(
            WalletEntry.objects.filter(wallet__currency=currency), data, "created_at"
        )
        if kind == "loyalty":
            rows = (
                qs.exclude(points_delta=0)
                .values("wallet__user_id")
                .annotate(
                    transactions=Count("id"),
                    earned=Sum("points_delta", filter=Q(points_delta__gt=0)),
                    redeemed=-Sum("points_delta", filter=Q(points_delta__lt=0)),
                    net_points=Sum("points_delta"),
                )
                .order_by("wallet__user_id")
            )
        else:
            rows = (
                qs.values("wallet__user_id", "kind")
                .annotate(
                    transactions=Count("id"),
                    credited=Sum("amount", filter=Q(amount__gt=0)),
                    debited=-Sum("amount", filter=Q(amount__lt=0)),
                    net=Sum("amount"),
                    last_transaction=Max("created_at"),
                )
                .order_by("wallet__user_id", "kind")
            )
    elif admin:
        rows = (
            report_dates(Refund.objects.filter(currency=currency), data, "created_at")
            .values(
                "id",
                "payment__order__order_number",
                "status",
                "destination",
                "amount",
                "wallet_amount",
                "supplemental_amount",
                "provider_refund_id",
                "created_at",
                "processed_at",
            )
            .order_by("-created_at", "pk")
        )
    else:
        rows = (
            report_dates(
                SellerLedgerEntry.objects.filter(
                    currency=currency,
                    seller=user,
                    entry_type="refund",
                ),
                data,
                "occurred_at",
            )
            .values(
                "id",
                "seller_order__seller_order_number",
                "return_request_id",
                "gross_amount",
                "tax_amount",
                "commission_amount",
                "net_amount",
                "occurred_at",
            )
            .order_by("-occurred_at", "pk")
        )
    rows = list(rows[: limit + 1])
    if len(rows) > limit:
        raise ValidationError(
            "This report exceeds the configured row limit. Narrow the date range."
        )
    return rows


def report_document(kind, currency, rows, output):
    if output == "xlsx":
        from openpyxl import Workbook

        book = Workbook(write_only=True)
        sheet = book.create_sheet("Report")
        sheet.append(["currency", currency])
        if rows:
            sheet.append(list(rows[0]))
            for row in rows:
                sheet.append([safe_csv(value) for value in row.values()])
        target = io.BytesIO()
        book.save(target)
        content = target.getvalue()
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        from fpdf import FPDF

        from apps.billing.pdf import clean

        pdf = FPDF(orientation="L", format="A3")
        pdf.set_auto_page_break(auto=True, margin=12)
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(
            0,
            9,
            clean(f"{kind.replace('_', ' ').title()} report - {currency}"),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.set_font("Helvetica", size=7)
        if rows:
            with pdf.table(line_height=4, text_align="LEFT") as table:
                table.row([clean(key.replace("_", " ")) for key in rows[0]])
                for row in rows:
                    table.row(
                        [
                            clean("" if value is None else str(value))
                            for value in row.values()
                        ]
                    )
        else:
            pdf.cell(0, 6, "No matching records.")
        content, mime = bytes(pdf.output()), "application/pdf"
    response = HttpResponse(content, content_type=mime)
    response["Content-Disposition"] = f'attachment; filename="{kind}-report.{output}"'
    response["Cache-Control"] = "private, no-store"
    return response
