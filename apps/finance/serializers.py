from apps.common import api_serializers as serializers
from apps.storefront.currency import STORE_CURRENCIES

from .models import (
    CommissionRule,
    SellerLedgerEntry,
    Settlement,
    SettlementHistory,
    SettlementLine,
)


class CommissionRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CommissionRule
        fields = "__all__"
        read_only_fields = ("id", "created_at", "updated_at")


class SellerLedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = SellerLedgerEntry
        fields = (
            "id",
            "seller",
            "seller_order",
            "return_request",
            "entry_type",
            "currency",
            "gross_amount",
            "tax_amount",
            "commission_amount",
            "net_amount",
            "commission_rate",
            "description",
            "metadata",
            "occurred_at",
            "created_at",
        )


class SettlementLineSerializer(serializers.ModelSerializer):
    ledger_entry_type = serializers.CharField(
        source="ledger_entry.entry_type", read_only=True
    )

    class Meta:
        model = SettlementLine
        fields = ("id", "ledger_entry", "ledger_entry_type", "amount")


class SettlementHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = SettlementHistory
        fields = ("id", "status", "actor", "note", "created_at")


class SettlementSerializer(serializers.ModelSerializer):
    lines = SettlementLineSerializer(many=True, read_only=True)
    status_history = SettlementHistorySerializer(many=True, read_only=True)

    class Meta:
        model = Settlement
        fields = (
            "id",
            "seller",
            "status",
            "currency",
            "amount",
            "period_start",
            "period_end",
            "payout_reference",
            "failure_code",
            "lines",
            "status_history",
            "approved_at",
            "paid_at",
            "created_at",
            "updated_at",
        )


class AdjustmentSerializer(serializers.Serializer):
    currency = serializers.ChoiceField(choices=STORE_CURRENCIES, required=False)
    seller = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=14, decimal_places=2)
    entry_type = serializers.ChoiceField(
        choices=(
            SellerLedgerEntry.EntryType.ADJUSTMENT,
            SellerLedgerEntry.EntryType.PENALTY,
        )
    )
    description = serializers.CharField(max_length=255)
    idempotency_key = serializers.CharField(max_length=160)


class SettlementCreateSerializer(serializers.Serializer):
    currency = serializers.ChoiceField(choices=STORE_CURRENCIES, required=False)
    seller = serializers.UUIDField()
    period_start = serializers.DateTimeField()
    period_end = serializers.DateTimeField()
    idempotency_key = serializers.CharField(max_length=128)


class SettlementTransitionSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=(
            Settlement.Status.APPROVED,
            Settlement.Status.PAID,
            Settlement.Status.FAILED,
        )
    )
    payout_reference = serializers.CharField(
        max_length=128, required=False, default="", allow_blank=True
    )
    failure_code = serializers.CharField(
        max_length=64, required=False, default="", allow_blank=True
    )
    note = serializers.CharField(required=False, default="", allow_blank=True)


class ReportQuerySerializer(serializers.Serializer):
    currency = serializers.ChoiceField(choices=STORE_CURRENCIES, required=False)
    report_currency = serializers.ChoiceField(choices=STORE_CURRENCIES, required=False)
    start = serializers.DateTimeField(required=False)
    end = serializers.DateTimeField(required=False)
    output = serializers.ChoiceField(
        choices=("json", "csv"), required=False, default="json"
    )


class FinanceReportSerializer(serializers.Serializer):
    currency = serializers.CharField()
    gross = serializers.DecimalField(max_digits=16, decimal_places=2)
    tax = serializers.DecimalField(max_digits=16, decimal_places=2)
    commission = serializers.DecimalField(max_digits=16, decimal_places=2)
    net = serializers.DecimalField(max_digits=16, decimal_places=2)


class FinanceReportDataSerializer(serializers.Serializer):
    summary = FinanceReportSerializer()
    entries = SellerLedgerEntrySerializer(many=True)


class FinanceReportEnvelopeSerializer(serializers.Serializer):
    status = serializers.CharField()
    data = FinanceReportDataSerializer()
