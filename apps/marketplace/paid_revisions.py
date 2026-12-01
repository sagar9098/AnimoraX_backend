"""Refund-first replacement: never reinterpret a captured payment amount."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.accounts.permissions import IsCustomer
from apps.common import api_serializers as serializers
from apps.orders.models import (
    Order,
    OrderItem,
    OrderStatus,
    OrderStatusHistory,
    SellerOrder,
)
from apps.orders.services.cancellation import cancel_customer_order
from apps.payments.models import Payment, Refund
from apps.payments.services.processor import PaymentError, create_refund

from .api import AdminResource, EnvelopeMixin
from .models import PaidOrderRevision
from .order_revisions import RevisionSerializer, revise_order


class PaidRevisionSerializer(serializers.ModelSerializer):
    replacement_order = serializers.UUIDField(
        source="revision.replacement_order_id", read_only=True, allow_null=True
    )
    amount_difference = serializers.DecimalField(
        source="revision.amount_difference",
        max_digits=14,
        decimal_places=2,
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = PaidOrderRevision
        fields = "__all__"
        read_only_fields = (
            "requested_by",
            "reviewed_by",
            "original_status",
            "status",
            "refund",
            "revision",
            "note",
            "created_at",
            "updated_at",
        )


class PaidRevisionCreateSerializer(RevisionSerializer):
    original_order = serializers.UUIDField()
    refund_and_repurchase_consent = serializers.BooleanField()

    def validate_refund_and_repurchase_consent(self, value):
        if not value:
            raise ValidationError(
                "Confirm that the original payment is refunded and the "
                "replacement requires a new payment."
            )
        return value


@transaction.atomic
def request_paid_revision(*, user, original_order, items, reason, idempotency_key):
    order = get_object_or_404(
        Order.objects.select_for_update(), pk=original_order, user=user
    )
    seller_orders = list(SellerOrder.objects.select_for_update().filter(order=order))
    previous = PaidOrderRevision.objects.filter(original_order=order).first()
    key_owner = PaidOrderRevision.objects.filter(
        idempotency_key=idempotency_key
    ).first()
    if key_owner and key_owner.original_order_id != order.pk:
        raise ValidationError("This paid revision request key was already used.")
    normalized = [
        {"order_item": str(row["order_item"]), "quantity": str(row["quantity"])}
        for row in items
    ]
    if previous:
        if (
            previous.idempotency_key != idempotency_key
            or previous.items != normalized
            or previous.reason != reason
        ):
            raise ValidationError(
                "This order already has a different paid revision request."
            )
        return previous
    payment = (
        Payment.objects.select_for_update()
        .filter(order=order, status="captured", refunded_amount=0)
        .first()
    )
    if (
        not payment
        or payment.amount != order.grand_total
        or order.payment_method not in {"online", "offline"}
    ):
        raise ValidationError("A fully captured online or offline order is required.")
    if order.status != "confirmed" or any(
        row.status != "confirmed" or row.shipments.exists() for row in seller_orders
    ):
        raise ValidationError(
            "Paid orders can be revised only before fulfilment starts."
        )
    owned = set(
        OrderItem.objects.filter(seller_order__order=order).values_list("pk", flat=True)
    )
    if any(row["order_item"] not in owned for row in items):
        raise ValidationError("Every revised item must belong to this order.")
    row = PaidOrderRevision.objects.create(
        original_order=order,
        requested_by=user,
        items=normalized,
        reason=reason,
        original_status=order.status,
        idempotency_key=idempotency_key,
    )
    order.status = OrderStatus.REVISION_PENDING
    order.save(update_fields=("status", "updated_at"))
    for suborder in seller_orders:
        suborder.status = OrderStatus.REVISION_PENDING
        suborder.save(update_fields=("status", "updated_at"))
        OrderStatusHistory.objects.create(
            order=order,
            seller_order=suborder,
            status=OrderStatus.REVISION_PENDING,
            actor=user,
            note="Buyer requested a refund-first order revision.",
        )
    OrderStatusHistory.objects.create(
        order=order,
        status=OrderStatus.REVISION_PENDING,
        actor=user,
        note="Order held pending refund-first revision review.",
    )
    return row


def finalize_paid_revision(request_id, actor):
    # Commit the fully refunded order cancellation and stock restoration even if
    # the replacement is no longer available. The buyer already has a refund.
    with transaction.atomic():
        row = (
            PaidOrderRevision.objects.select_for_update()
            .select_related("original_order__user", "refund", "revision")
            .get(pk=request_id)
        )
        if row.revision_id:
            return row
        payment = Payment.objects.select_for_update().get(order=row.original_order)
        if (
            not row.refund_id
            or row.refund.status != "processed"
            or payment.status != "refunded"
            or payment.refunded_amount != payment.amount
        ):
            raise ValidationError(
                "Wait for a verified full refund before creating the replacement."
            )
        cancel_customer_order(
            user=row.original_order.user,
            order_id=row.original_order_id,
            reason="Paid revision: full refund completed",
            allow_refunded=True,
        )
    parsed = RevisionSerializer(
        data={
            "items": row.items,
            "reason": row.reason,
            "idempotency_key": f"paid-{row.id}",
        }
    )
    parsed.is_valid(raise_exception=True)
    try:
        revision = revise_order(
            order_id=row.original_order_id,
            actor=actor,
            reconciled=True,
            **parsed.validated_data,
        )
    except Exception:
        PaidOrderRevision.objects.filter(pk=row.pk).update(
            status="manual_review",
            note=(
                "Full refund completed and original stock restored; "
                "replacement needs review."
            ),
        )
        raise ValidationError(
            "The original payment was refunded. The replacement could "
            "not be created; review current prices and availability."
        ) from None
    PaidOrderRevision.objects.filter(pk=row.pk).update(
        revision=revision,
        status="replacement_ready",
        reviewed_by=actor,
        note="Original payment fully refunded; replacement awaits its own payment.",
    )
    return PaidOrderRevision.objects.get(pk=row.pk)


class PaidRevisionCustomerViewSet(
    EnvelopeMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    GenericViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = PaidRevisionSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return PaidOrderRevision.objects.none()
        queryset = (
            PaidOrderRevision.objects.filter(original_order__user=self.request.user)
            .select_related("revision")
            .order_by("-created_at", "-pk")
        )
        original_order = self.request.query_params.get("original_order")
        if original_order:
            order_id = serializers.UUIDField().run_validation(original_order)
            queryset = queryset.filter(original_order_id=order_id)
        return queryset

    def create(self, request, *args, **kwargs):
        serializer = PaidRevisionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        data.pop("refund_and_repurchase_consent")
        row = request_paid_revision(user=request.user, **data)
        return Response(self.get_serializer(row).data, status=202)


class PaidRevisionReviewSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=("refund", "finalize", "reject"))
    note = serializers.CharField(min_length=3, max_length=500)
    manual_reference = serializers.CharField(
        max_length=128, required=False, default="", allow_blank=True
    )


class PaidRevisionAdminViewSet(AdminResource):
    serializer_class = PaidRevisionSerializer
    queryset = PaidOrderRevision.objects.select_related(
        "original_order__payment", "revision", "refund"
    )
    http_method_names = ("get", "post", "head", "options")
    search_fields = ("original_order__order_number", "status")

    def create(self, request, *args, **kwargs):
        raise ValidationError("The buyer must consent to refund and repurchase first.")

    @action(
        detail=True, methods=("post",), serializer_class=PaidRevisionReviewSerializer
    )
    def review(self, request, pk=None):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        row = self.get_object()
        if data["action"] == "finalize":
            row = finalize_paid_revision(row.pk, request.user)
            return Response(PaidRevisionSerializer(row).data)
        with transaction.atomic():
            row = (
                PaidOrderRevision.objects.select_for_update()
                .select_related("original_order__payment")
                .get(pk=row.pk)
            )
            if row.status != "requested":
                return Response(PaidRevisionSerializer(row).data)
            if data["action"] == "reject":
                order = Order.objects.select_for_update().get(pk=row.original_order_id)
                if order.status != "revision_pending":
                    raise ValidationError(
                        "This order's payment state changed; review it before "
                        "rejecting."
                    )
                order.status = row.original_status
                order.save(update_fields=("status", "updated_at"))
                for suborder in order.seller_orders.select_for_update():
                    suborder.status = row.original_status
                    suborder.save(update_fields=("status", "updated_at"))
                    OrderStatusHistory.objects.create(
                        order=order,
                        seller_order=suborder,
                        status=row.original_status,
                        actor=request.user,
                        note=data["note"],
                    )
                row.status = "rejected"
                row.reviewed_by = request.user
                row.note = data["note"]
                row.save()
                return Response(PaidRevisionSerializer(row).data)
            payment = row.original_order.payment
            if (
                payment.provider.adapter_code == "internal_cash"
                and not data["manual_reference"]
            ):
                raise ValidationError(
                    "Record the completed bank/cash refund transfer reference first."
                )
            row.status = "refund_requested"
            row.reviewed_by = request.user
            row.note = data["note"]
            row.save()
        # Provider I/O is outside database locks; this claim prevents replay.
        try:
            refund, _ = create_refund(
                payment_id=payment.pk,
                amount=payment.amount,
                reason=row.reason,
                idempotency_key=f"paid-revision-refund-{row.pk}",
                actor=request.user,
                manual_reference=data["manual_reference"],
            )
        except PaymentError as error:
            uncertain_refund = Refund.objects.filter(
                idempotency_key=f"paid-revision-refund-{row.pk}", payment=payment
            ).first()
            PaidOrderRevision.objects.filter(pk=row.pk).update(
                refund=uncertain_refund,
                status="manual_review",
                note="Refund attempt needs provider-side review before any retry.",
            )
            raise ValidationError(
                "The refund could not be confirmed. Review the provider "
                "before retrying."
            ) from error
        PaidOrderRevision.objects.filter(pk=row.pk).update(
            refund=refund, status="refund_pending"
        )
        if refund.status == "processed":
            row = finalize_paid_revision(row.pk, request.user)
        else:
            row = PaidOrderRevision.objects.get(pk=row.pk)
        return Response(PaidRevisionSerializer(row).data)
