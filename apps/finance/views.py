import csv

from django.contrib.auth import get_user_model
from django.http import HttpResponse
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from apps.accounts.permissions import IsAdmin, IsSeller
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common.spreadsheets import safe_csv

from .models import CommissionRule, SellerLedgerEntry, Settlement
from .serializers import (
    AdjustmentSerializer,
    CommissionRuleSerializer,
    FinanceReportEnvelopeSerializer,
    FinanceReportSerializer,
    ReportQuerySerializer,
    SellerLedgerEntrySerializer,
    SettlementCreateSerializer,
    SettlementSerializer,
    SettlementTransitionSerializer,
)
from .services import (
    FinanceError,
    create_adjustment,
    create_settlement,
    reconcile_finance,
    seller_report,
    transition_settlement,
)

User = get_user_model()


def _raise_finance(error):
    raise ValidationError({"finance": str(error)}) from error


def _validate_report_output(output):
    from apps.marketplace.policies import business_settings

    config = business_settings()
    if not config.reports_enabled:
        raise ValidationError("Reports are currently disabled by the administrator.")
    if output == "csv" and not config.report_exports_enabled:
        raise ValidationError(
            "Report downloads are currently disabled by the administrator."
        )


def _seller_csv_response(*, seller_id, totals, entries):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="seller-{seller_id}-finance.csv"'
    )
    writer = csv.writer(response)
    writer.writerow(("summary", "currency", "gross", "tax", "commission", "net"))
    writer.writerow(
        (
            "totals",
            totals["currency"],
            totals["gross"],
            totals["tax"],
            totals["commission"],
            totals["net"],
        )
    )
    writer.writerow(())
    writer.writerow(
        (
            "id",
            "entry_type",
            "currency",
            "gross_amount",
            "tax_amount",
            "commission_amount",
            "net_amount",
            "description",
            "occurred_at",
        )
    )
    for entry in entries:
        writer.writerow(
            (
                entry.id,
                entry.entry_type,
                entry.currency,
                entry.gross_amount,
                entry.tax_amount,
                entry.commission_amount,
                entry.net_amount,
                safe_csv(entry.description),
                entry.occurred_at.isoformat(),
            )
        )
    return response


class SuccessEnvelopeMixin:
    pagination_class = CataloguePageNumberPagination

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page or queryset, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response({"status": "success", "data": serializer.data})

    def retrieve(self, request, *args, **kwargs):
        return Response(
            {"status": "success", "data": self.get_serializer(self.get_object()).data}
        )


class SellerLedgerViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = SellerLedgerEntrySerializer
    queryset = SellerLedgerEntry.objects.none()

    def get_queryset(self):
        return SellerLedgerEntry.objects.filter(seller=self.request.user)


class SellerSettlementViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsSeller,)
    serializer_class = SettlementSerializer
    queryset = Settlement.objects.none()

    def get_queryset(self):
        return Settlement.objects.filter(seller=self.request.user).prefetch_related(
            "lines__ledger_entry", "status_history"
        )


class SellerReportView(GenericAPIView):
    permission_classes = (IsSeller,)
    serializer_class = FinanceReportEnvelopeSerializer

    def get(self, request):
        query = ReportQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        parameters = dict(query.validated_data)
        output = parameters.pop("output")
        _validate_report_output(output)
        try:
            totals, entries = seller_report(seller=request.user, **parameters)
        except FinanceError as error:
            _raise_finance(error)
        if output == "csv":
            return _seller_csv_response(
                seller_id=request.user.id,
                totals=totals,
                entries=entries,
            )
        return Response(
            {
                "status": "success",
                "data": {
                    "summary": FinanceReportSerializer(totals).data,
                    "entries": SellerLedgerEntrySerializer(entries, many=True).data,
                },
            }
        )


class AdminCommissionRuleViewSet(SuccessEnvelopeMixin, ModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = CommissionRuleSerializer
    queryset = CommissionRule.objects.all()


class AdminLedgerViewSet(SuccessEnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (IsAdmin,)
    serializer_class = SellerLedgerEntrySerializer
    queryset = SellerLedgerEntry.objects.select_related(
        "seller", "seller_order", "return_request"
    )

    @action(detail=False, methods=("post",))
    def reconcile(self, request, **kwargs):
        created = reconcile_finance()
        return Response({"status": "success", "data": {"created_entries": created}})

    @action(detail=False, methods=("post",))
    def adjustments(self, request, **kwargs):
        serializer = AdjustmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            seller = User.objects.get(pk=serializer.validated_data.pop("seller"))
            entry, created = create_adjustment(
                seller=seller,
                actor=request.user,
                **serializer.validated_data,
            )
        except User.DoesNotExist as error:
            raise NotFound("Seller does not exist.") from error
        except FinanceError as error:
            _raise_finance(error)
        return Response(
            {"status": "success", "data": self.get_serializer(entry).data},
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )


class AdminSettlementViewSet(
    SuccessEnvelopeMixin, mixins.CreateModelMixin, ReadOnlyModelViewSet
):
    permission_classes = (IsAdmin,)
    serializer_class = SettlementSerializer
    queryset = Settlement.objects.select_related("seller").prefetch_related(
        "lines__ledger_entry", "status_history"
    )

    def create(self, request, *args, **kwargs):
        serializer = SettlementCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            seller = User.objects.get(pk=serializer.validated_data.pop("seller"))
            settlement, created = create_settlement(
                seller=seller,
                actor=request.user,
                **serializer.validated_data,
            )
        except User.DoesNotExist as error:
            raise NotFound("Seller does not exist.") from error
        except FinanceError as error:
            _raise_finance(error)
        return Response(
            {"status": "success", "data": self.get_serializer(settlement).data},
            status=(status.HTTP_201_CREATED if created else status.HTTP_200_OK),
        )

    @action(detail=True, methods=("post",))
    def transition(self, request, pk=None, **kwargs):
        serializer = SettlementTransitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            settlement = transition_settlement(
                settlement=self.get_object(),
                actor=request.user,
                **serializer.validated_data,
            )
        except FinanceError as error:
            _raise_finance(error)
        return Response(
            {"status": "success", "data": self.get_serializer(settlement).data}
        )


class AdminReportView(GenericAPIView):
    permission_classes = (IsAdmin,)
    serializer_class = FinanceReportEnvelopeSerializer

    def get(self, request, seller_id):
        try:
            seller = User.objects.get(pk=seller_id)
        except User.DoesNotExist as error:
            raise NotFound("Seller does not exist.") from error
        query = ReportQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        parameters = dict(query.validated_data)
        output = parameters.pop("output")
        _validate_report_output(output)
        try:
            totals, entries = seller_report(seller=seller, **parameters)
        except FinanceError as error:
            _raise_finance(error)
        if output == "csv":
            response = HttpResponse(content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = (
                f'attachment; filename="seller-{seller_id}-finance.csv"'
            )
            writer = csv.writer(response)
            writer.writerow(
                ("summary", "currency", "gross", "tax", "commission", "net")
            )
            writer.writerow(
                (
                    "totals",
                    totals["currency"],
                    totals["gross"],
                    totals["tax"],
                    totals["commission"],
                    totals["net"],
                )
            )
            writer.writerow(())
            writer.writerow(
                (
                    "id",
                    "entry_type",
                    "currency",
                    "gross_amount",
                    "tax_amount",
                    "commission_amount",
                    "net_amount",
                    "description",
                    "occurred_at",
                )
            )
            for entry in entries:
                writer.writerow(
                    (
                        entry.id,
                        entry.entry_type,
                        entry.currency,
                        entry.gross_amount,
                        entry.tax_amount,
                        entry.commission_amount,
                        entry.net_amount,
                        safe_csv(entry.description),
                        entry.occurred_at.isoformat(),
                    )
                )
            return response
        return Response(
            {
                "status": "success",
                "data": {
                    "summary": FinanceReportSerializer(totals).data,
                    "entries": SellerLedgerEntrySerializer(entries, many=True).data,
                },
            }
        )
