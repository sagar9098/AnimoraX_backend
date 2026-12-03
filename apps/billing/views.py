import uuid

from django.db.models import Q
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.accounts.roles import ADMIN_ROLE
from apps.common import api_serializers as serializers

from .models import Invoice
from .pdf import render_invoice_pdf
from .services import email_invoices


class InvoiceSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(source="order.order_number", read_only=True)
    package_number = serializers.CharField(
        source="seller_order.seller_order_number", read_only=True
    )
    seller_name = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = (
            "id",
            "number",
            "status",
            "order",
            "order_number",
            "seller_order",
            "package_number",
            "seller_name",
            "supply_type",
            "currency",
            "taxable_total",
            "tax_total",
            "shipping_total",
            "grand_total",
            "issued_at",
            "emailed_at",
        )
        read_only_fields = fields

    def get_seller_name(self, invoice) -> str:
        return invoice.data.get("supplier", {}).get("store_name", "")


class InvoiceEmailThrottle(UserRateThrottle):
    rate = "10/hour"


def _is_admin(user):
    return user.is_superuser or user.groups.filter(name=ADMIN_ROLE).exists()


class InvoiceViewSet(ReadOnlyModelViewSet):
    """Customers see their own invoices, sellers the ones they issued."""

    serializer_class = InvoiceSerializer
    permission_classes = (IsAuthenticated,)

    def get_queryset(self):
        user = self.request.user
        queryset = Invoice.objects.select_related(
            "order__user", "seller_order", "seller"
        )
        if not _is_admin(user):
            queryset = queryset.filter(Q(order__user=user) | Q(seller=user))
        order = self.request.query_params.get("order")
        if order:
            try:
                queryset = queryset.filter(order_id=uuid.UUID(order))
            except ValueError as error:
                raise ValidationError({"order": "Must be a valid UUID."}) from error
        packages = self.request.query_params.get("seller_orders")
        if packages:
            try:
                ids = [uuid.UUID(value) for value in packages.split(",")[:100]]
            except ValueError as error:
                raise ValidationError(
                    {"seller_orders": "Must be comma-separated UUIDs."}
                ) from error
            queryset = queryset.filter(seller_order_id__in=ids)
        return queryset.order_by("issued_at")

    def list(self, request, *args, **kwargs):
        # Unfiltered listings are capped; pass ?order= or ?seller_orders= to scope.
        queryset = self.get_queryset()
        if not {"order", "seller_orders"} & set(request.query_params):
            queryset = queryset.order_by("-issued_at")[:200]
        serializer = self.get_serializer(queryset, many=True)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {"status": "success", "data": self.get_serializer(self.get_object()).data}
        )

    @extend_schema(
        parameters=[OpenApiParameter("download", bool, required=False)],
        responses={(200, "application/pdf"): bytes},
    )
    @action(detail=True, methods=("get",), url_path="pdf")
    def pdf(self, request, pk=None, **kwargs):
        invoice = self.get_object()
        filename = f"{invoice.number.replace('/', '-')}.pdf"
        disposition = (
            "inline" if request.query_params.get("download") == "0" else "attachment"
        )
        response = HttpResponse(
            render_invoice_pdf(invoice), content_type="application/pdf"
        )
        response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(request=None, responses=dict)
    @action(
        detail=True,
        methods=("post",),
        url_path="email",
        throttle_classes=(InvoiceEmailThrottle,),
    )
    def email(self, request, pk=None, **kwargs):
        invoice = self.get_object()
        if invoice.order.user_id != request.user.id and not _is_admin(request.user):
            raise ValidationError(
                {"invoice": "Only the customer can request this email."}
            )
        if invoice.status != Invoice.Status.ISSUED:
            raise ValidationError({"invoice": "Cancelled invoices cannot be emailed."})
        sent = email_invoices([invoice])
        if not sent:
            raise ValidationError(
                {"invoice": "The email could not be sent. Please try again later."}
            )
        return Response({"status": "success", "data": {"emailed": True}})
