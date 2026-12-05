"""Refund-first replacement: never reinterpret a captured payment amount."""

from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.accounts.permissions import IsCustomer
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.orders.models import (
    Order,
    OrderItem,
    OrderStatus,
    OrderStatusHistory,
    SellerOrder,
)
from apps.orders.services.cancellation import cancel_customer_order
from apps.payments.models import Payment, Refund
from apps.payments.services.processor import PaymentError, create_refund, settled_amount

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
    settlement_mode = serializers.ChoiceField(
        choices=("original_refund", "wallet_difference"), default="original_refund"
    )
    wallet_credit_consent = serializers.BooleanField(default=False)
    maximum_additional_amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, default=Decimal("0")
    )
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
def request_paid_revision(
    *,
    user,
    original_order,
    items,
    reason,
    idempotency_key,
    settlement_mode="original_refund",
    wallet_credit_consent=False,
    maximum_additional_amount=Decimal("0"),
):
    if settlement_mode == "wallet_difference" and not wallet_credit_consent:
        raise ValidationError("Explicit consent to a store-credit refund is required.")
    order = get_object_or_404(
        Order.objects.select_for_update(), pk=original_order, user=user
    )
    if settlement_mode == "wallet_difference":
        from apps.storefront.currency import get_store_currency

        from .policies import require_feature

        require_feature("wallet_enabled")
        if order.currency != get_store_currency():
            raise ValidationError("Wallet settlement requires the store base currency.")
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
            previous.maximum_additional_amount != maximum_additional_amount
            or previous.settlement_mode != settlement_mode
            or previous.idempotency_key != idempotency_key
            or previous.items != normalized
            or previous.reason != reason
        ):
            raise ValidationError(
                "This order already has a different paid revision request."
            )
        return previous
    payment = (
        Payment.objects.select_for_update()
        .filter(order=order, status__in=("captured", "partially_refunded"))
        .first()
    )
    if (
        not payment
        or settled_amount(payment) != order.grand_total
        or order.payment_method not in {"online", "offline"}
    ):
        raise ValidationError("A fully captured online or offline order is required.")
    if (
        settlement_mode == "wallet_difference"
        and payment.amount - payment.refunded_amount != order.grand_total
    ):
        raise ValidationError(
            "Use an original-method refund for an order with supplementary captures."
        )
    if Refund.objects.filter(payment=payment, status="pending").exists():
        raise ValidationError(
            "Resolve the existing refund before requesting an order revision."
        )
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
        settlement_mode=settlement_mode,
        maximum_additional_amount=maximum_additional_amount,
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
            PaidOrderRevision.objects.select_for_update(**row_lock_options())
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
            or settled_amount(payment) != 0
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
    action = serializers.ChoiceField(
        choices=("refund", "finalize", "reject", "wallet_settle")
    )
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
    def review(self, request, pk=None, **kwargs):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        row = self.get_object()
        if data["action"] == "wallet_settle":
            row = settle_wallet_difference(
                row.pk, request.user, review_note=data["note"]
            )
            return Response(PaidRevisionSerializer(row).data)
        if row.settlement_mode == "wallet_difference" and data["action"] not in {
            "reject"
        }:
            raise ValidationError(
                "This request consented to wallet settlement. Use its wallet action."
            )
        if data["action"] == "finalize":
            row = finalize_paid_revision(row.pk, request.user)
            return Response(PaidRevisionSerializer(row).data)
        with transaction.atomic():
            row = (
                PaidOrderRevision.objects.select_for_update(**row_lock_options())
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
                amount=row.original_order.grand_total,
                reason=row.reason[:255],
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


@transaction.atomic
def settle_wallet_difference(request_id, actor, review_note=""):
    from apps.accounts.models import User
    from apps.payments.services.processor import complete_refund
    from apps.storefront.currency import get_store_currency

    from .policies import require_feature
    from .wallets import wallet_change

    require_feature("wallet_enabled")
    row = (
        PaidOrderRevision.objects.select_for_update(**row_lock_options())
        .select_related("original_order__user")
        .get(pk=request_id)
    )
    if row.settlement_mode != "wallet_difference":
        raise ValidationError("The buyer did not consent to wallet settlement.")
    if row.revision_id:
        return row
    if row.status != "requested":
        raise ValidationError("This request is not awaiting wallet settlement.")
    order = Order.objects.select_for_update().get(pk=row.original_order_id)
    User.objects.select_for_update().get(pk=order.user_id)
    payment = Payment.objects.select_for_update().get(order=order)
    if order.currency != get_store_currency():
        raise ValidationError(
            "Wallet differences use the store base currency. "
            "Use an original-method refund for this order."
        )
    if (
        order.status != "revision_pending"
        or payment.status not in ("captured", "partially_refunded")
        or payment.amount - payment.refunded_amount != order.grand_total
        or settled_amount(payment) != order.grand_total
    ):
        raise ValidationError("The order's financial state changed. Review it first.")
    if any(
        part.status != "revision_pending" or part.shipments.exists()
        for part in order.seller_orders.select_for_update()
    ):
        raise ValidationError("Fulfilment has started. This order cannot be revised.")
    if Refund.objects.filter(payment=payment, status="pending").exists():
        raise ValidationError("Resolve the existing refund before wallet settlement.")
    refund = Refund.objects.create(
        payment=payment,
        amount=order.grand_total,
        currency=payment.currency,
        destination="wallet",
        reason=row.reason[:255],
        idempotency_key=f"paid-wallet-refund-{row.pk}",
        provider_refund_id=f"wallet-credit-{row.pk}",
    )
    wallet_change(
        user=order.user,
        currency=order.currency,
        amount=order.grand_total,
        kind="refund",
        reference=f"paid-wallet-credit-{row.pk}",
        reason="Buyer-consented paid revision store credit",
        actor=actor,
        order=order,
    )
    complete_refund(refund_id=refund.pk, source_key=f"wallet-{row.pk}", actor=actor)
    parsed = RevisionSerializer(
        data={
            "items": row.items,
            "reason": row.reason,
            "idempotency_key": f"paid-wallet-{row.pk}",
        }
    )
    parsed.is_valid(raise_exception=True)
    # New order payment debits this credit atomically. If extra funds or stock are
    # unavailable, every credit, refund, invoice and stock change rolls back.
    revision = revise_order(
        order_id=order.pk,
        actor=actor,
        reconciled=True,
        replacement_payment_method="wallet",
        **parsed.validated_data,
    )
    if revision.amount_difference > row.maximum_additional_amount:
        raise ValidationError(
            "The price increase exceeds the buyer's approved maximum. "
            "Reject and request fresh consent."
        )
    row.refund = refund
    row.revision = revision
    row.reviewed_by = actor
    row.status = "replacement_ready"
    row.note = review_note or (
        "Settled via buyer-consented store credit; "
        "the wallet paid only the net difference."
    )
    row.save(
        update_fields=(
            "refund",
            "revision",
            "reviewed_by",
            "status",
            "note",
            "updated_at",
        )
    )
    return row
