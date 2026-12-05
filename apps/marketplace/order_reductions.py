"""Before-fulfilment quantity reductions with original-method partial refunds."""

import json
from copy import deepcopy
from decimal import ROUND_HALF_UP, Decimal

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.forms.models import model_to_dict
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.accounts.permissions import IsCustomer
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.inventory.models import InventoryReservation
from apps.inventory.services.stock import (
    adjust_inventory,
    consume_reservation,
    reserve_inventory_for_checkout,
)
from apps.orders.models import Order, OrderStatusHistory
from apps.payments.models import Payment, Refund
from apps.payments.services.processor import PaymentError, create_refund, settled_amount

from .api import AdminResource, EnvelopeMixin
from .models import OrderReduction, PaidOrderRevision
from .order_revisions import RevisionSerializer


def money(value):
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def plain(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def freeze(order, status, actor, note):
    order.status = status
    order.save(update_fields=("status", "updated_at"))
    for part in order.seller_orders.select_for_update():
        part.status = status
        part.save(update_fields=("status", "updated_at"))
    OrderStatusHistory.objects.create(
        order=order, status=status, actor=actor, note=note
    )


@transaction.atomic
def request_reduction(
    *,
    user,
    order_id,
    items,
    reason,
    idempotency_key,
    wallet_extra_consent=False,
    maximum_additional_amount=Decimal("0"),
    extra_payment_method="wallet",
    gateway_extra_consent=False,
):
    from apps.billing.models import Invoice
    from apps.carts.services.cart import CartError, validate_variant

    order = get_object_or_404(Order.objects.select_for_update(), pk=order_id, user=user)
    requested = {str(row["order_item"]): str(row["quantity"]) for row in items}
    previous = OrderReduction.objects.filter(idempotency_key=idempotency_key).first()
    if previous:
        if (
            previous.order_id != order.pk
            or previous.proposed["requested"] != requested
            or previous.proposed.get("extra_payment_method", "wallet")
            != extra_payment_method
            or previous.proposed.get("gateway_extra_consent", False)
            != gateway_extra_consent
            or previous.reason != reason
            or previous.proposed.get("wallet_extra_consent", False)
            != wallet_extra_consent
            or Decimal(previous.proposed.get("maximum_additional_amount", "0"))
            != maximum_additional_amount
        ):
            raise ValidationError(
                "This reduction key was already used for another request."
            )
        return previous
    if order.status != "confirmed" or any(
        part.status != "confirmed" or part.shipments.exists()
        for part in order.seller_orders.all()
    ):
        raise ValidationError("Reduce quantities only before fulfilment starts.")
    if (
        order.reductions.exclude(
            status__in=("completed", "rejected", "expired")
        ).exists()
        or PaidOrderRevision.objects.filter(original_order=order).exists()
    ):
        raise ValidationError("Resolve the existing revision first.")
    payment = get_object_or_404(Payment.objects.select_for_update(), order=order)
    if (
        payment.status not in ("captured", "partially_refunded")
        or settled_amount(payment) != order.grand_total
    ):
        raise ValidationError("The order needs a fully reconciled payment.")
    if Refund.objects.filter(payment=payment, status="pending").exists():
        raise ValidationError("Resolve the pending refund first.")
    if order.seller_orders.filter(finance_ledger_entries__isnull=False).exists():
        raise ValidationError("Posted earnings require an assisted return instead.")
    lines = []
    for part in order.seller_orders.select_related("warehouse", "seller"):
        lines.extend(
            part.items.select_related(
                "variant__product__base_unit",
                "inventory_reservation__inventory__warehouse",
            )
        )
    if not lines:
        raise ValidationError("This order has no editable items.")
    if set(requested) != {str(item.pk) for item in lines}:
        raise ValidationError(
            "Supply every existing item. Keep a positive quantity; "
            "removal uses the replacement flow."
        )
    proposed = []
    changed = False
    for item in lines:
        quantity = Decimal(requested[str(item.pk)])
        if not item.variant or not item.variant.requires_shipping:
            raise ValidationError(
                "In-place reductions currently support physical products."
            )
        try:
            validate_variant(item.variant, quantity, check_stock=False)
        except CartError as error:
            raise ValidationError(str(error)) from error
        if (
            not item.inventory_reservation
            or item.inventory_reservation.status != "consumed"
        ):
            raise ValidationError("The original inventory must be reconciled first.")
        changed |= quantity != item.quantity
        ratio = quantity / item.quantity
        data = {
            key: str(money(getattr(item, key) * ratio))
            for key in (
                "subtotal",
                "promotion_discount",
                "coupon_discount",
                "tax_amount",
            )
        }
        components = [
            {**component, "amount": str(money(Decimal(component["amount"]) * ratio))}
            for component in item.tax_components
        ]
        if components:
            data["tax_amount"] = str(
                sum((Decimal(row["amount"]) for row in components), Decimal(0))
            )
        data.update(id=str(item.pk), quantity=str(quantity), tax_components=components)
        data["total"] = str(
            money(
                Decimal(data["subtotal"])
                - Decimal(data["promotion_discount"])
                - Decimal(data["coupon_discount"])
                + Decimal(data["tax_amount"])
            )
        )
        if quantity > item.quantity:
            data["promotion_discount"] = str(item.promotion_discount)
            data["coupon_discount"] = str(item.coupon_discount)
            net = (
                Decimal(data["subtotal"])
                - item.promotion_discount
                - item.coupon_discount
            )
            if components:
                for component in components:
                    component["amount"] = str(
                        money(net * Decimal(component["rate"]) / 100)
                    )
                data["tax_amount"] = str(
                    sum(
                        (Decimal(component["amount"]) for component in components),
                        Decimal(0),
                    )
                )
            else:
                data["tax_amount"] = str(money(net * item.tax_rate / 100))
            data["total"] = str(money(net + Decimal(data["tax_amount"])))
        proposed.append(data)
    if not changed:
        raise ValidationError("Change at least one quantity.")
    subtotal = sum((Decimal(row["subtotal"]) for row in proposed), Decimal(0))
    coupon = order.checkout_quote.cart.coupon
    if coupon and subtotal < coupon.minimum_order_amount:
        raise ValidationError(
            "The reduced order would not meet its coupon minimum. "
            "Use the replacement flow."
        )
    freight_discount = order.discount_total - sum(
        (item.promotion_discount + item.coupon_discount for item in lines), Decimal(0)
    )
    total = (
        sum((Decimal(row["total"]) for row in proposed), order.shipping_total)
        - freight_discount
    )
    refund_amount = money(order.grand_total - total)
    if refund_amount < 0:
        from apps.storefront.currency import get_store_currency

        from .policies import require_feature

        require_feature(
            "online_payment_enabled"
            if extra_payment_method == "gateway"
            else "wallet_enabled"
        )
        if extra_payment_method == "gateway":
            if not gateway_extra_consent:
                raise ValidationError(
                    "Explicit extra gateway payment consent is required."
                )
        elif order.currency != get_store_currency() or not wallet_extra_consent:
            raise ValidationError(
                "Extra wallet charges require explicit consent "
                "in the store base currency."
            )
        if -refund_amount > maximum_additional_amount:
            raise ValidationError(
                "The extra charge exceeds the buyer's approved maximum."
            )
    elif any(Decimal(requested[str(item.pk)]) > item.quantity for item in lines):
        raise ValidationError(
            "Do not combine an increased quantity with a price reduction; "
            "submit separate changes."
        )
    row = OrderReduction.objects.create(
        order=order,
        requested_by=user,
        reason=reason,
        idempotency_key=idempotency_key,
        before_snapshot=plain(
            {
                "order": model_to_dict(order),
                "items": [model_to_dict(item) for item in lines],
                "invoices": [
                    {"id": str(invoice.pk), **model_to_dict(invoice)}
                    for invoice in Invoice.objects.filter(order=order)
                ],
            }
        ),
        proposed={
            "requested": requested,
            "wallet_extra_consent": wallet_extra_consent,
            "extra_payment_method": extra_payment_method,
            "gateway_extra_consent": gateway_extra_consent,
            "maximum_additional_amount": str(maximum_additional_amount),
            "items": proposed,
            "grand_total": str(total),
        },
        refund_amount=refund_amount,
    )
    freeze(
        order,
        "revision_pending",
        user,
        "Quantity change awaiting payment reconciliation.",
    )
    return row


def updated_pricing(snapshot, items, *, base=False):
    result = deepcopy(snapshot)
    by_variant = {str(item.variant_id): item for item in items}
    for line in result.get("lines", []):
        item = by_variant.get(line["variant_id"])
        if not item:
            raise ValidationError("The pricing snapshot no longer matches the order.")
        ratio = item.quantity / Decimal(line["quantity"])
        line["quantity"] = str(item.quantity)
        for field in ("subtotal", "promotion_discount", "coupon_discount", "total"):
            line[field] = (
                str(money(Decimal(line[field]) * ratio))
                if base
                else str(getattr(item, field))
            )
        line["tax"] = (
            str(money(Decimal(line["tax"]) * ratio)) if base else str(item.tax_amount)
        )
        if base:
            for component in line.get("tax_components", []):
                component["amount"] = str(money(Decimal(component["amount"]) * ratio))
        else:
            line["tax_components"] = item.tax_components
        promotions = line.get("applied_promotions", [])
        allocated = Decimal(0)
        for index, promotion in enumerate(promotions):
            amount = (
                Decimal(line["promotion_discount"]) - allocated
                if index == len(promotions) - 1
                else min(
                    Decimal(line["promotion_discount"]) - allocated,
                    money(Decimal(promotion["amount"]) * ratio),
                )
            )
            promotion["amount"] = str(amount)
            allocated += amount
    for name, field in (
        ("subtotal", "subtotal"),
        ("item_discount", "promotion_discount"),
        ("coupon_discount", "coupon_discount"),
        ("tax", "tax"),
        ("grand_total", "total"),
    ):
        result[name] = str(
            sum((Decimal(line[field]) for line in result.get("lines", [])), Decimal(0))
        )
    result["total_discount"] = str(
        Decimal(result["item_discount"]) + Decimal(result["coupon_discount"])
    )
    if "base_pricing" in result:
        result["base_pricing"] = updated_pricing(
            result["base_pricing"], items, base=True
        )
    return result


@transaction.atomic
def finalize_reduction(row_id, actor):
    from apps.billing.models import Invoice
    from apps.billing.services import _next_number, build_invoice_data

    order_id = OrderReduction.objects.values_list("order_id", flat=True).get(pk=row_id)
    Payment.objects.select_for_update().filter(order_id=order_id).first()
    Order.objects.select_for_update().get(pk=order_id)
    row = (
        OrderReduction.objects.select_for_update(**row_lock_options())
        .select_related("refund")
        .get(pk=row_id)
    )
    if row.status == "completed":
        return row
    if row.status in {"rejected", "expired"}:
        raise ValidationError("This order change is closed.")
    from .models import OrderExtraCharge

    late_charge = (
        OrderExtraCharge.objects.filter(
            change=row, status="captured", captured_at__gte=row.payment_deadline
        ).first()
        if row.payment_deadline
        else None
    )
    if late_charge:
        from .order_recovery import expire_change, refund_expired_charge

        expire_change(row.pk, late_capture=True)
        transaction.on_commit(
            lambda: refund_expired_charge(late_charge.pk), robust=True
        )
        row.refresh_from_db()
        return row
    if row.proposed.get("full_edit"):
        if row.refund_amount > 0 and (
            not row.refund_id or row.refund.status != "processed"
        ):
            raise ValidationError("Wait for the provider-confirmed order-edit refund.")
        from .staff_order_edits import apply_staff_edit

        return apply_staff_edit(row, actor)
    if row.refund_amount > 0 and (
        not row.refund_id or row.refund.status != "processed"
    ):
        raise ValidationError("Wait for a verified partial refund.")
    if row.refund_amount < 0 and not row.wallet_entry_id:
        from .models import OrderExtraCharge

        if not OrderExtraCharge.objects.filter(
            change=row, status="captured", amount=-row.refund_amount
        ).exists():
            raise ValidationError("The extra charge has not been verified.")
    order = Order.objects.select_for_update().get(pk=row.order_id)
    if order.status != "revision_pending":
        raise ValidationError("The order state changed. Review it before finalizing.")
    if row.wallet_entry_id and (
        row.wallet_entry.amount != row.refund_amount
        or row.wallet_entry.wallet.user_id != order.user_id
        or row.wallet_entry.wallet.currency != order.currency
    ):
        raise ValidationError("The extra payment does not match this order change.")
    from apps.inventory.services.stock import release_order_reservation

    for reservation in InventoryReservation.objects.select_for_update().filter(
        pk__in=row.stock_holds, status="active"
    ):
        release_order_reservation(reservation=reservation)
    targets = {line["id"]: line for line in row.proposed["items"]}
    subtotal = discount = tax = Decimal(0)
    for part in order.seller_orders.select_for_update():
        old_lines = list(part.items.all())
        part_discount = part.discount_total - sum(
            (item.promotion_discount + item.coupon_discount for item in old_lines),
            Decimal(0),
        )
        part_subtotal = part_tax = Decimal(0)
        for item in part.items.select_for_update(**row_lock_options()).select_related(
            "inventory_reservation__inventory__warehouse", "variant"
        ):
            target = targets[str(item.pk)]
            quantity = Decimal(target["quantity"])
            if quantity != item.quantity:
                old = item.inventory_reservation
                adjust_inventory(
                    warehouse=old.inventory.warehouse,
                    variant=item.variant,
                    actor=part.seller,
                    deltas={"on_hand_quantity": old.quantity},
                    reference=order.order_number,
                    note="Restore allocation before applying approved quantity change.",
                    idempotency_key=f"reduce-restore-{row.pk}-{item.pk}",
                )
                reservation = reserve_inventory_for_checkout(
                    inventory=old.inventory,
                    quantity=quantity,
                    customer=order.user,
                    idempotency_key=f"reduce-reserve-{row.pk}-{item.pk}",
                    reference_id=str(item.pk),
                    expires_at=None,
                )
                consume_reservation(reservation=reservation, actor=part.seller)
                item.inventory_reservation = reservation
            item.quantity = quantity
            for field in (
                "subtotal",
                "promotion_discount",
                "coupon_discount",
                "tax_amount",
                "total",
            ):
                setattr(item, field, Decimal(target[field]))
            item.tax_components = target["tax_components"]
            item.save(
                update_fields=(
                    "inventory_reservation",
                    "quantity",
                    "subtotal",
                    "promotion_discount",
                    "coupon_discount",
                    "tax_amount",
                    "total",
                    "tax_components",
                )
            )
            part_subtotal += item.subtotal
            part_discount += item.promotion_discount + item.coupon_discount
            part_tax += item.tax_amount
        part.merchandise_subtotal, part.discount_total, part.tax_total = (
            part_subtotal,
            part_discount,
            part_tax,
        )
        part.grand_total = (
            part_subtotal - part_discount + part_tax + part.shipping_total
        )
        part.save(
            update_fields=(
                "merchandise_subtotal",
                "discount_total",
                "tax_total",
                "grand_total",
                "updated_at",
            )
        )
        subtotal += part_subtotal
        discount += part_discount
        tax += part_tax
    order.subtotal, order.discount_total, order.tax_total = subtotal, discount, tax
    order.grand_total = subtotal - discount + tax + order.shipping_total
    payment = Payment.objects.select_for_update().get(order=order)
    if settled_amount(payment) != order.grand_total:
        raise ValidationError(
            "The verified payment does not reconcile with the proposed order."
        )
    order.pricing_snapshot = updated_pricing(
        order.pricing_snapshot,
        [item for part in order.seller_orders.all() for item in part.items.all()],
    )
    order.save(
        update_fields=(
            "subtotal",
            "discount_total",
            "tax_total",
            "grand_total",
            "pricing_snapshot",
            "updated_at",
        )
    )
    for invoice in Invoice.objects.select_for_update().filter(order=order):
        data = build_invoice_data(invoice.seller_order, invoice.supply_type)
        totals = data["totals"]
        for party in ("supplier", "customer"):
            if party in invoice.data:
                data[party] = invoice.data[party]
        invoice.financial_year, invoice.number = _next_number(
            invoice.seller, timezone.now()
        )
        invoice.data = {**data, "number": invoice.number}
        for field, key in (
            ("taxable_total", "taxable"),
            ("cgst_total", "cgst"),
            ("sgst_total", "sgst"),
            ("igst_total", "igst"),
            ("tax_total", "tax"),
            ("shipping_total", "shipping"),
            ("grand_total", "grand_total"),
        ):
            setattr(invoice, field, Decimal(totals[key]))
        invoice.issued_at = timezone.now()
        invoice.emailed_at = None
        invoice.email_attempts = 0
        invoice.email_error = ""
        invoice.save()
    freeze(
        order,
        "confirmed",
        actor,
        "Verified quantity-change settlement reconciled; original order ID retained.",
    )
    row.status = "completed"
    row.reviewed_by = actor
    row.save(update_fields=("status", "reviewed_by", "updated_at"))
    return row


class ReductionSerializer(serializers.ModelSerializer):
    gateway_charge = serializers.SerializerMethodField()

    def get_gateway_charge(self, row):
        from .models import OrderExtraCharge

        try:
            charge = row.gateway_charge
        except OrderExtraCharge.DoesNotExist:
            return None
        return {
            "id": str(charge.pk),
            "status": charge.status,
            "amount": str(charge.amount),
            "currency": charge.currency,
            "checkout_url": charge.checkout_url,
            "refunded_amount": str(charge.refunded_amount),
            "manual": charge.provider.adapter_code == "internal_cash",
        }

    class Meta:
        model = OrderReduction
        fields = "__all__"


class ReductionCreateSerializer(RevisionSerializer):
    extra_payment_method = serializers.ChoiceField(
        choices=("wallet", "gateway"), default="wallet"
    )
    gateway_extra_consent = serializers.BooleanField(default=False)
    wallet_extra_consent = serializers.BooleanField(default=False)
    maximum_additional_amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, default=Decimal("0")
    )
    order_id = serializers.UUIDField()


class ReductionReviewSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=("approve", "finalize", "reject"))
    note = serializers.CharField(min_length=3, max_length=500)
    manual_reference = serializers.CharField(
        max_length=128, required=False, default="", allow_blank=True
    )


class GatewayStartSerializer(serializers.Serializer):
    provider = serializers.SlugField(max_length=64)


class OriginalInvoiceMixin:
    @action(detail=True, methods=("get",), url_path="original-invoice")
    def original_invoice(self, request, pk=None, **kwargs):
        from django.http import HttpResponse

        from apps.billing.models import Invoice
        from apps.billing.pdf import render_invoice_pdf

        row = self.get_object()
        invoice_id = serializers.UUIDField().run_validation(
            request.query_params.get("invoice")
        )
        snapshot = next(
            (
                entry
                for entry in row.before_snapshot.get("invoices", [])
                if str(entry.get("id")) == str(invoice_id)
            ),
            None,
        )
        if snapshot is not None and row.proposed.get("full_edit"):
            from apps.accounts.permissions import IsAdmin

            if (
                not IsAdmin().has_permission(request, self)
                and row.order.user_id != request.user.pk
            ):
                if str(snapshot.get("seller_order")) != row.proposed.get(
                    "seller_order"
                ):
                    snapshot = None
        if snapshot is None:
            from rest_framework.exceptions import NotFound

            raise NotFound("This revision has no such original invoice.")
        invoice = Invoice()
        for field in Invoice._meta.concrete_fields:
            if field.name in snapshot:
                value = snapshot[field.name]
                parser = (
                    field.target_field.to_python
                    if field.is_relation
                    else field.to_python
                )
                setattr(
                    invoice, field.attname, parser(value) if value is not None else None
                )
        response = HttpResponse(
            render_invoice_pdf(invoice), content_type="application/pdf"
        )
        response["Content-Disposition"] = (
            f'attachment; filename="original-invoice-{invoice_id}.pdf"'
        )
        response["Cache-Control"] = "private, no-store"
        return response


class CustomerReductionViewSet(
    OriginalInvoiceMixin,
    EnvelopeMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    GenericViewSet,
):
    permission_classes = (IsCustomer,)
    serializer_class = ReductionSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return OrderReduction.objects.none()
        qs = (
            OrderReduction.objects.select_related("gateway_charge")
            .filter(order__user=self.request.user)
            .order_by("-created_at", "-pk")
        )
        order_id = self.request.query_params.get("order")
        if order_id:
            qs = qs.filter(order_id=serializers.UUIDField().run_validation(order_id))
        return qs

    @extend_schema(
        request=ReductionCreateSerializer, responses={202: ReductionSerializer}
    )
    def create(self, request, **kwargs):
        form = ReductionCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = request_reduction(user=request.user, **form.validated_data)
        return Response(self.get_serializer(row).data, status=202)

    @action(detail=True, methods=("post",), url_path="gateway-payment")
    @extend_schema(request=GatewayStartSerializer, responses=ReductionSerializer)
    def gateway_payment(self, request, pk=None, **kwargs):
        from apps.payments.models import PaymentProvider

        from .gateway_order_changes import start_charge

        form = GatewayStartSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = self.get_object()
        provider = get_object_or_404(
            PaymentProvider, code=form.validated_data["provider"], is_active=True
        )
        start_charge(row.pk, request.user, provider)
        row.refresh_from_db()
        return Response(ReductionSerializer(row).data)

    @action(detail=True, methods=("post",), url_path="verify-gateway-payment")
    @extend_schema(request=None, responses=ReductionSerializer)
    def verify_gateway_payment(self, request, pk=None, **kwargs):
        from .gateway_order_changes import verify_charge
        from .models import OrderExtraCharge

        class EmptySerializer(serializers.Serializer):
            pass

        form = EmptySerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = self.get_object()
        charge = get_object_or_404(OrderExtraCharge, change=row)
        verify_charge(charge)
        row.refresh_from_db()
        return Response(ReductionSerializer(row).data)


class AdminReductionViewSet(OriginalInvoiceMixin, AdminResource):
    serializer_class = ReductionSerializer
    queryset = OrderReduction.objects.select_related(
        "order", "refund", "gateway_charge"
    ).order_by("-created_at", "-pk")
    http_method_names = ("get", "post", "head", "options")

    def create(self, request, *args, **kwargs):
        raise ValidationError("The buyer must request a quantity reduction first.")

    @action(detail=True, methods=("post",))
    @extend_schema(request=ReductionReviewSerializer, responses=ReductionSerializer)
    def review(self, request, pk=None, **kwargs):
        form = ReductionReviewSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        row = self.get_object()
        if data["action"] == "finalize":
            return Response(
                self.get_serializer(finalize_reduction(row.pk, request.user)).data
            )
        with transaction.atomic():
            row = OrderReduction.objects.select_for_update().get(pk=row.pk)
            if row.status == "awaiting_payment" and data["action"] == "reject":
                from .models import OrderExtraCharge

                if OrderExtraCharge.objects.filter(change=row).exists():
                    raise ValidationError(
                        "An external checkout exists. "
                        "Verify its outcome before releasing stock."
                    )
            elif row.status != "requested":
                return Response(self.get_serializer(row).data)
            order = Order.objects.select_for_update().get(pk=row.order_id)
            if order.status != "revision_pending":
                raise ValidationError("The order state changed. Review it first.")
            row.reviewed_by = request.user
            row.note = data["note"]
            if data["action"] == "reject":
                from apps.inventory.services.stock import release_order_reservation

                for hold in InventoryReservation.objects.select_for_update().filter(
                    pk__in=row.stock_holds, status="active"
                ):
                    release_order_reservation(reservation=hold)
                row.status = "rejected"
                row.save()
                freeze(order, "confirmed", request.user, data["note"])
                return Response(self.get_serializer(row).data)
            if (
                row.refund_amount < 0
                and row.proposed.get("extra_payment_method") == "gateway"
            ):
                from apps.inventory.services.stock import InventoryError

                from .gateway_order_changes import approve_gateway_change

                try:
                    row = approve_gateway_change(row, request.user, data["note"])
                except InventoryError as error:
                    raise ValidationError(
                        "Additional stock is unavailable; no payment was started."
                    ) from error
                return Response(self.get_serializer(row).data)
            if row.refund_amount <= 0:
                from apps.inventory.services.stock import InventoryError

                from .policies import require_feature
                from .wallets import wallet_change

                try:
                    with transaction.atomic():
                        if row.refund_amount < 0:
                            require_feature("wallet_enabled")
                            row.wallet_entry = wallet_change(
                                user=order.user,
                                currency=order.currency,
                                amount=row.refund_amount,
                                kind="purchase",
                                reference=f"order-extra-{row.pk}",
                                reason="Buyer-approved quantity increase",
                                actor=request.user,
                                order=order,
                            )
                        row.status = "refunding"
                        row.save()
                        row = finalize_reduction(row.pk, request.user)
                except InventoryError as error:
                    raise ValidationError(
                        "Extra stock is unavailable; no extra funds were debited."
                    ) from error
                return Response(self.get_serializer(row).data)
            payment = Payment.objects.get(order=order)
            if (
                payment.provider.adapter_code == "internal_cash"
                and not data["manual_reference"]
            ):
                raise ValidationError(
                    "Supply the completed bank/cash refund reference."
                )
            row.status = "refunding"
            row.save()
        try:
            refund, _ = create_refund(
                payment_id=payment.pk,
                amount=row.refund_amount,
                reason=row.reason[:255],
                idempotency_key=f"order-reduction-{row.pk}",
                actor=request.user,
                manual_reference=data["manual_reference"],
            )
        except PaymentError as error:
            refund = Refund.objects.filter(
                idempotency_key=f"order-reduction-{row.pk}", payment=payment
            ).first()
            OrderReduction.objects.filter(pk=row.pk).update(
                status="manual_review", refund=refund
            )
            raise ValidationError(
                "Refund outcome needs provider review before finalization."
            ) from error
        OrderReduction.objects.filter(pk=row.pk).update(
            refund=refund, status="refund_pending"
        )
        if refund.status == "processed":
            row = finalize_reduction(row.pk, request.user)
        else:
            row.refresh_from_db()
        return Response(self.get_serializer(row).data)
