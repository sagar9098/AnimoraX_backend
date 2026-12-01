from decimal import Decimal

from apps.common import api_serializers as serializers

from .models import (
    ReturnEvidence,
    ReturnItem,
    ReturnReplacement,
    ReturnRequest,
    ReturnStatusHistory,
    ReversePickup,
    ReversePickupAttempt,
)


class ReturnItemInputSerializer(serializers.Serializer):
    order_item = serializers.UUIDField()
    quantity = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001")
    )


class ReturnRequestCreateSerializer(serializers.Serializer):
    seller_order = serializers.UUIDField()
    resolution = serializers.ChoiceField(choices=ReturnRequest.Resolution.choices)
    reason = serializers.CharField(max_length=120)
    customer_note = serializers.CharField(required=False, default="", allow_blank=True)
    idempotency_key = serializers.CharField(max_length=128)
    items = ReturnItemInputSerializer(many=True, allow_empty=False)
    evidence = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        default=list,
        max_length=8,
    )


class ReturnItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReturnItem
        fields = (
            "id",
            "order_item",
            "quantity",
            "refund_amount",
            "policy_snapshot",
        )


class ReturnEvidenceSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = ReturnEvidence
        fields = ("id", "asset", "url", "created_at")

    def get_url(self, evidence):
        if evidence.asset_id:
            return f"/api/backend/uploads/{evidence.asset_id}/download/"
        return evidence.url


class ReturnHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ReturnStatusHistory
        fields = ("id", "status", "actor", "note", "created_at")


class ReversePickupAttemptSerializer(serializers.ModelSerializer):
    provider_code = serializers.CharField(source="provider.code", read_only=True)

    class Meta:
        model = ReversePickupAttempt
        fields = (
            "id",
            "provider_code",
            "outcome",
            "rate",
            "safe_error_code",
            "selection_reason",
            "created_at",
        )


class ReversePickupSerializer(serializers.ModelSerializer):
    label_url = serializers.SerializerMethodField()

    def get_label_url(self, obj):
        label = obj.labels.order_by("-created_at").first()
        return (
            f"/api/backend/shipping/labels/{label.id}/download.pdf/"
            if label
            else obj.label_url
        )

    provider_code = serializers.CharField(
        source="provider.code", read_only=True, allow_null=True
    )
    attempts = ReversePickupAttemptSerializer(many=True, read_only=True)

    class Meta:
        model = ReversePickup
        fields = (
            "id",
            "provider_code",
            "status",
            "provider_shipment_id",
            "tracking_number",
            "label_url",
            "label_format",
            "rate",
            "currency",
            "failure_code",
            "attempts",
            "created_at",
            "updated_at",
        )


class ReturnReplacementSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReturnReplacement
        fields = (
            "id",
            "status",
            "reference",
            "item_snapshot",
            "created_at",
            "completed_at",
        )


class ReturnRequestSerializer(serializers.ModelSerializer):
    items = ReturnItemSerializer(many=True, read_only=True)
    evidence = ReturnEvidenceSerializer(many=True, read_only=True)
    status_history = ReturnHistorySerializer(many=True, read_only=True)
    reverse_pickup = ReversePickupSerializer(read_only=True, allow_null=True)
    replacement = ReturnReplacementSerializer(read_only=True, allow_null=True)

    class Meta:
        model = ReturnRequest
        fields = (
            "id",
            "order",
            "seller_order",
            "customer",
            "status",
            "resolution",
            "reason",
            "customer_note",
            "review_note",
            "refund",
            "items",
            "evidence",
            "reverse_pickup",
            "replacement",
            "status_history",
            "requested_at",
            "approved_at",
            "rejected_at",
            "received_at",
            "completed_at",
            "updated_at",
        )


class ReviewSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, default="", allow_blank=True)


class IdempotencySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128)


class RefundProcessSerializer(IdempotencySerializer):
    manual_reference = serializers.CharField(
        max_length=128, required=False, default="", allow_blank=True
    )
