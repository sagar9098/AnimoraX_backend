from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin, IsSeller
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.orders.models import Order, SellerOrder
from apps.payments.models import Payment, PaymentProvider, Refund

from .api import EnvelopeMixin
from .models import (
    OfflinePaymentMethod,
    OrderEditCollection,
    OrderExtraCharge,
    OrderReduction,
)
from .payment_fields import validate_payment_details
from .policies import business_settings


class CollectionInput(serializers.Serializer):
    method = serializers.ChoiceField(choices=("cod", "offline"))
    offline_method = serializers.UUIDField(required=False)
    payment_details = serializers.DictField(required=False, default=dict)
    reference = serializers.CharField(
        max_length=128, required=False, allow_blank=True, default=""
    )


class CollectionReceipt(serializers.Serializer):
    reference = serializers.CharField(min_length=3, max_length=128)


class ManualRefundReceipt(CollectionReceipt):
    refund = serializers.UUIDField()


class ManualCollectionRefundView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsAdmin,)
    serializer_class = ManualRefundReceipt

    def get(self, request):
        rows = (
            Refund.objects.filter(
                recovery_extra_charge__provider__adapter_code="internal_cash",
                status="pending",
            )
            .select_related("payment__order")
            .order_by("created_at")
        )
        return Response(
            {
                "results": [
                    {
                        "id": str(row.pk),
                        "amount": str(row.amount),
                        "currency": row.currency,
                        "order_number": row.payment.order.order_number,
                    }
                    for row in rows[:100]
                ]
            }
        )

    @transaction.atomic
    def post(self, request):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        initial = get_object_or_404(
            Refund,
            pk=form.validated_data["refund"],
            recovery_extra_charge__provider__adapter_code="internal_cash",
        )
        Payment.objects.select_for_update().get(pk=initial.payment_id)
        refund = Refund.objects.select_for_update().get(pk=initial.pk)
        reference = form.validated_data["reference"]
        if refund.status == "processed":
            if refund.manual_reference != reference:
                raise ValidationError(
                    "This refund already has a different transfer receipt."
                )
            OrderEditCollection.objects.filter(
                change=refund.recovery_extra_charge.change
            ).update(status="refunded")
            return Response({"status": "processed"})
        if (
            refund.status != "pending"
            or refund.gateway_parts.exclude(
                provider__adapter_code="internal_cash"
            ).exists()
        ):
            raise ValidationError(
                "Only pending manual collection refunds can be reconciled here."
            )
        refund.manual_reference = reference
        refund.save(update_fields=("manual_reference", "updated_at"))
        refund.gateway_parts.update(status="processed", provider_refund_id=reference)
        from apps.payments.services.processor import complete_refund

        complete_refund(
            refund_id=refund.pk,
            source_key=f"manual-collection-{refund.pk}",
            actor=request.user,
        )
        OrderEditCollection.objects.filter(
            change=refund.recovery_extra_charge.change
        ).update(status="refunded")
        return Response({"status": "processed"})


@transaction.atomic
def collect_due(collection_id, actor, reference):
    initial = OrderEditCollection.objects.select_related("change").get(pk=collection_id)
    Payment.objects.select_for_update().get(order_id=initial.change.order_id)
    Order.objects.select_for_update().get(pk=initial.change.order_id)
    OrderReduction.objects.select_for_update().get(pk=initial.change_id)
    collection = (
        OrderEditCollection.objects.select_for_update(**row_lock_options())
        .select_related("change__gateway_charge")
        .get(pk=collection_id)
    )
    if collection.status != "pending":
        if collection.reference != reference:
            raise ValidationError("This collection already has a different receipt.")
        return collection
    if collection.method == "offline" and reference != collection.reference:
        raise ValidationError("Confirm the bank reference submitted by the customer.")
    from .gateway_order_changes import capture_charge

    charge = collection.change.gateway_charge
    capture_charge(
        charge_id=charge.pk,
        amount=charge.amount,
        currency=charge.currency,
        provider_payment_id=reference,
        provider_order_id=charge.provider_order_id,
    )
    collection.change.refresh_from_db()
    collection.status = (
        "refund_pending" if collection.change.stock_released_at else "collected"
    )
    collection.reference, collection.collected_by, collection.collected_at = (
        reference,
        actor,
        timezone.now(),
    )
    collection.save(
        update_fields=(
            "status",
            "reference",
            "collected_by",
            "collected_at",
            "updated_at",
        )
    )
    return collection


class OrderCollectionView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = CollectionInput

    def row(self, request, pk):
        row = get_object_or_404(
            OrderReduction.objects.select_related("order"),
            pk=pk,
            proposed__full_edit=True,
        )
        self.staff = IsAdmin().has_permission(request, self) or (
            IsSeller().has_permission(request, self)
            and SellerOrder.objects.filter(
                pk=row.proposed.get("seller_order"), seller=request.user
            ).exists()
        )
        if row.order.user_id != request.user.pk and not self.staff:
            raise PermissionDenied()
        return row

    def get(self, request, pk):
        row = self.row(request, pk)
        config = business_settings()
        collection = OrderEditCollection.objects.filter(change=row).first()
        charge = OrderExtraCharge.objects.filter(change=row).first()
        return Response(
            {
                "amount": str(-row.refund_amount),
                "currency": row.order.currency,
                "can_choose": row.status == "awaiting_payment"
                and not charge
                and row.refund_amount < 0,
                "cod_enabled": config.order_edit_cod_enabled and config.cod_enabled,
                "offline_enabled": config.order_edit_offline_enabled
                and config.offline_payment_enabled,
                "staff": self.staff,
                "methods": list(
                    OfflinePaymentMethod.objects.filter(is_active=True).values(
                        "id", "name", "instructions", "field_schema"
                    )
                ),
                "collection": {
                    "id": str(collection.pk),
                    "method": collection.method,
                    "status": collection.status,
                    "reference": collection.reference,
                    "payment_details": collection.payment_details,
                }
                if collection
                else None,
            }
        )

    @transaction.atomic
    def post(self, request, pk):
        initial = self.row(request, pk)
        if initial.order.user_id != request.user.pk:
            raise PermissionDenied(
                "The customer must choose and consent to the payment method."
            )
        Payment.objects.select_for_update().get(order=initial.order)
        Order.objects.select_for_update().get(pk=initial.order_id)
        row = OrderReduction.objects.select_for_update().get(pk=pk)
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        data, config = form.validated_data, business_settings()
        if (
            not config.order_editing_enabled
            or row.status != "awaiting_payment"
            or row.refund_amount >= 0
        ):
            raise ValidationError(
                "This order has no selectable extra-payment collection."
            )
        if row.payment_deadline and row.payment_deadline <= timezone.now():
            raise ValidationError("The payment deadline has expired.")
        if OrderExtraCharge.objects.filter(change=row).exists():
            raise ValidationError(
                "An existing checkout/collection must be reconciled first."
            )
        method = None
        details = {}
        if data["method"] == "cod":
            if not config.order_edit_cod_enabled or not config.cod_enabled:
                raise ValidationError("COD order-edit dues are disabled.")
            from apps.storefront.currency import get_store_currency

            if row.order.currency != get_store_currency() or not any(
                line["variant_snapshot"].get("requires_shipping")
                for line in row.proposed["items"]
            ):
                raise ValidationError(
                    "COD dues require physical goods in store currency."
                )
        else:
            if (
                not config.order_edit_offline_enabled
                or not config.offline_payment_enabled
            ):
                raise ValidationError("Offline order-edit dues are disabled.")
            method = get_object_or_404(
                OfflinePaymentMethod, pk=data.get("offline_method"), is_active=True
            )
            if not data["reference"].strip():
                raise ValidationError("Provide the bank transaction reference.")
            details = validate_payment_details(
                method.field_schema, data["payment_details"]
            )
        collection = OrderEditCollection.objects.create(
            change=row,
            method=data["method"],
            offline_method=method,
            reference=data["reference"].strip(),
            payment_details=details,
            method_snapshot={
                "name": method.name,
                "instructions": method.instructions,
                "fields": method.field_schema,
            }
            if method
            else {},
        )
        provider, _ = PaymentProvider.objects.get_or_create(
            code="internal-order-collection",
            defaults={
                "name": "Verified cash/bank order dues",
                "adapter_code": "internal_cash",
                "is_active": False,
                "key_secret_env_var": "INTERNAL_NOT_EXTERNAL",
                "webhook_secret_env_var": "INTERNAL_NOT_EXTERNAL",
            },
        )
        OrderExtraCharge.objects.create(
            change=row,
            provider=provider,
            amount=-row.refund_amount,
            currency=row.order.currency,
            status="created",
            provider_order_id=str(collection.pk),
        )
        if collection.method == "cod":
            row.payment_deadline = None
            row.save(update_fields=("payment_deadline", "updated_at"))
            from .order_reductions import finalize_reduction

            finalize_reduction(row.pk, request.user)
        return self.get(request, pk)

    def patch(self, request, pk):
        row = self.row(request, pk)
        if not self.staff:
            raise PermissionDenied(
                "Only the assigned seller or an administrator can confirm funds."
            )
        form = CollectionReceipt(data=request.data)
        form.is_valid(raise_exception=True)
        collection = get_object_or_404(OrderEditCollection, change=row)
        collect_due(collection.pk, request.user, form.validated_data["reference"])
        return self.get(request, pk)
