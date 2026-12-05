"""Scoped staff editing using the existing order-difference settlement ledger."""

import hashlib
import json
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from uuid import uuid4

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.forms.models import model_to_dict
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin
from apps.billing.models import Invoice
from apps.carts.services.cart import CartError, validate_variant
from apps.catalogue.services.tax import TaxResolver, is_intra_state
from apps.checkout.serializers import AddressSerializer
from apps.common import api_serializers as serializers
from apps.common.db_locks import row_lock_options
from apps.inventory.models import Inventory, InventoryReservation
from apps.inventory.services.stock import (
    InventoryError,
    adjust_inventory,
    consume_reservation,
    release_order_reservation,
    reserve_inventory_for_checkout,
)
from apps.orders.models import Order, OrderItem, OrderStatusHistory, SellerOrder
from apps.orders.services.creation import _product_snapshot, _variant_snapshot
from apps.payments.models import Payment, Refund
from apps.payments.services.processor import PaymentError, create_refund, settled_amount
from apps.products.models import ProductVariant

from .api import EnvelopeMixin
from .models import OrderReduction, PaidOrderRevision
from .order_reductions import (
    OriginalInvoiceMixin,
    ReductionSerializer,
    finalize_reduction,
    freeze,
    money,
    plain,
)
from .policies import business_settings
from .tax_policies import product_tax_components

TERMINAL = ("completed", "rejected", "expired")
EDITABLE = (
    "pending",
    "payment_pending",
    "payment_failed",
    "confirmed",
    "processing",
    "packed",
)


class EditLineSerializer(serializers.Serializer):
    order_item = serializers.UUIDField(required=False, allow_null=True)
    variant = serializers.UUIDField()
    quantity = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001")
    )
    unit_price = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=0, required=False
    )
    discount = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, required=False
    )


class EditSerializer(serializers.Serializer):
    items = EditLineSerializer(many=True, allow_empty=False)
    reason = serializers.CharField(min_length=3, max_length=500)
    idempotency_key = serializers.CharField(max_length=100)
    base_updated_at = serializers.DateTimeField()
    address = AddressSerializer(required=False)
    billing_address = AddressSerializer(required=False)
    shipping_total = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, required=False
    )
    status = serializers.ChoiceField(
        choices=("confirmed", "processing", "packed", "payment_pending"), required=False
    )
    manual_reference = serializers.CharField(
        max_length=128, required=False, allow_blank=True, default=""
    )

    def validate_items(self, rows):
        existing = [row["order_item"] for row in rows if row.get("order_item")]
        variants = [row["variant"] for row in rows]
        if (
            len(rows) > 100
            or len(existing) != len(set(existing))
            or len(variants) != len(set(variants))
        ):
            raise ValidationError("Supply up to 100 distinct variants and order items.")
        return rows


def require_edit(actor, part):
    config = business_settings()
    admin = actor.is_superuser or actor.groups.filter(name="admin").exists()
    if not config.order_editing_enabled or (
        not admin and not config.seller_order_editing_enabled
    ):
        raise ValidationError("Order editing is disabled by the administrator.")
    if not admin and part.seller_id != actor.pk:
        from rest_framework.exceptions import PermissionDenied

        raise PermissionDenied("Edit only your own seller order.")
    return config


def lock_order(order_id):
    # Financial paths share the primary-payment lock before the order lock.
    payment = Payment.objects.select_for_update().filter(order_id=order_id).first()
    order = Order.objects.select_for_update().get(pk=order_id)
    return order, payment


def assert_editable(order, part, payment):
    if order.status not in EDITABLE or part.status not in EDITABLE:
        raise ValidationError(
            "Edit an order before shipment, delivery, cancellation or a return."
        )
    if (
        part.shipments.exclude(status="cancelled").exists()
        or part.finance_ledger_entries.exists()
    ):
        raise ValidationError(
            "A dispatched shipment or posted earnings require a return workflow."
        )
    if (
        OrderReduction.objects.filter(order=order).exclude(status__in=TERMINAL).exists()
        or PaidOrderRevision.objects.filter(original_order=order).exists()
    ):
        raise ValidationError("Resolve the existing order revision first.")
    if payment:
        if (
            payment.status not in ("captured", "partially_refunded")
            or settled_amount(payment) != order.grand_total
        ):
            raise ValidationError(
                "Resolve the existing checkout/payment outcome before editing."
            )
        if payment.refunds.filter(status="pending").exists():
            raise ValidationError("Resolve the pending refund before editing.")
    elif order.payment_method not in ("cod", "online", "offline"):
        raise ValidationError(
            "This payment method needs reconciled payment records before editing."
        )


def edit_snapshot(order):
    return plain(
        {
            "order": model_to_dict(order),
            "parts": [
                {"id": str(part.pk), **model_to_dict(part)}
                for part in order.seller_orders.all()
            ],
            "items": [
                {"id": str(item.pk), **model_to_dict(item)}
                for item in OrderItem.objects.filter(seller_order__order=order)
            ],
            "invoices": [
                {"id": str(invoice.pk), **model_to_dict(invoice)}
                for invoice in Invoice.objects.filter(order=order)
            ],
        }
    )


def address_snapshot(data, fallback):
    if data is None:
        return dict(fallback)
    result = {
        key: value
        for key, value in data.items()
        if key not in {"id", "is_default", "label", "created_at", "updated_at"}
    }
    country = str(result.get("country_code", "")).upper()
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        raise ValidationError("Use a two-letter destination country code.")
    result["country_code"] = country
    return result


def order_exchange_rate(order):
    snapshot = order.pricing_snapshot
    exchange = snapshot.get("exchange")
    if not exchange:
        if (
            snapshot.get("base_pricing", {}).get("currency", order.currency)
            != order.currency
        ):
            raise ValidationError("The order's original exchange rate is missing.")
        return Decimal(1)
    try:
        rate = Decimal(exchange["rate"])
        if (
            not rate.is_finite()
            or rate <= 0
            or exchange["currency"] != order.currency
            or exchange["base_currency"]
            != snapshot.get("base_pricing", {}).get(
                "currency", exchange["base_currency"]
            )
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, InvalidOperation) as error:
        raise ValidationError(
            "The order's original exchange rate is invalid."
        ) from error
    return rate


def update_base_pricing(order, snapshot, edited_lines):
    if not snapshot.get("exchange") and "base_pricing" not in snapshot:
        return
    rate = order_exchange_rate(order)
    original = order.pricing_snapshot
    base = deepcopy(original.get("base_pricing") or {})
    previous = {line["variant_id"]: line for line in original.get("lines", [])}
    previous_base = {line["variant_id"]: line for line in base.get("lines", [])}
    edited = {line["id"]: line for line in edited_lines}
    base_lines = []
    fields = (
        "quantity",
        "unit_price",
        "subtotal",
        "promotion_discount",
        "coupon_discount",
        "tax",
        "total",
    )
    for line in snapshot["lines"]:
        old = previous.get(line["variant_id"])
        old_base = previous_base.get(line["variant_id"])
        if (
            old
            and old_base
            and all(Decimal(line[key]) == Decimal(old[key]) for key in fields)
            and line.get("tax_components", []) == old.get("tax_components", [])
        ):
            base_line = deepcopy(old_base)
            base_line["item_id"] = line["item_id"]
        else:
            base_line = deepcopy(line)
            proposed = edited.get(line["item_id"], {})
            base_price = (
                Decimal(proposed["base_unit_price"])
                if "base_unit_price" in proposed
                else money(Decimal(line["unit_price"]) / rate)
            )
            subtotal = money(base_price * Decimal(line["quantity"]))
            discount = min(subtotal, money(Decimal(line["promotion_discount"]) / rate))
            coupon = min(
                subtotal - discount, money(Decimal(line["coupon_discount"]) / rate)
            )
            net = subtotal - discount - coupon
            components = base_line.get("tax_components", [])
            for component in components:
                component["amount"] = str(money(net * Decimal(component["rate"]) / 100))
            tax = (
                sum(
                    (Decimal(component["amount"]) for component in components),
                    Decimal(0),
                )
                if components
                else money(Decimal(line["tax"]) / rate)
            )
            base_line.update(
                unit_price=str(base_price),
                subtotal=str(subtotal),
                promotion_discount=str(discount),
                coupon_discount=str(coupon),
                tax=str(tax),
                total=str(net + tax),
            )
            for promotion in base_line.get("applied_promotions", []):
                promotion["amount"] = str(money(Decimal(promotion["amount"]) / rate))
        base_lines.append(base_line)
    base["currency"] = snapshot.get("exchange", {}).get("base_currency", order.currency)
    base["staff_edit"] = snapshot["staff_edit"]
    base["lines"] = base_lines
    for key, field in (
        ("subtotal", "subtotal"),
        ("item_discount", "promotion_discount"),
        ("coupon_discount", "coupon_discount"),
        ("tax", "tax"),
        ("grand_total", "total"),
    ):
        base[key] = str(sum((Decimal(line[field]) for line in base_lines), Decimal(0)))
    base["total_discount"] = str(
        Decimal(base["item_discount"]) + Decimal(base["coupon_discount"])
    )
    if snapshot.get("shipping_coupon"):
        old_shipping = original.get("shipping_coupon", {}).get("sellers", {})
        old_base_shipping = base.get("shipping_coupon", {}).get("sellers", {})
        shipping = {
            seller: old_base_shipping[seller]
            if seller in old_base_shipping
            and Decimal(value) == Decimal(old_shipping.get(seller, "0"))
            else str(money(Decimal(value) / rate))
            for seller, value in snapshot["shipping_coupon"]["sellers"].items()
        }
        base["shipping_coupon"] = {
            "sellers": shipping,
            "total": str(
                sum((Decimal(value) for value in shipping.values()), Decimal(0))
            ),
        }
    snapshot["base_pricing"] = base


def price_lines(part, data, config, destination):
    current = {str(item.pk): item for item in part.items.select_related("variant")}
    exchange_rate = order_exchange_rate(part.order)
    base_lines = {
        line["variant_id"]: line
        for line in part.order.pricing_snapshot.get("base_pricing", {}).get("lines", [])
    }
    resolver = TaxResolver(destination)
    result = []
    for row in data["items"]:
        old = current.get(str(row.get("order_item")))
        if row.get("order_item") and not old:
            raise ValidationError(
                "An edited line does not belong to this seller order."
            )
        variant = get_object_or_404(
            ProductVariant.objects.select_related(
                "product__seller",
                "product__category__tax_category",
                "product__category__return_policy",
                "product__base_unit",
            ).prefetch_related("product__taxes"),
            pk=row["variant"],
            product__seller=part.seller,
        )
        if not variant.is_active or variant.product.status != "approved":
            raise ValidationError("Choose an active approved product variant.")
        try:
            validate_variant(variant, row["quantity"], check_stock=False)
        except CartError as error:
            raise ValidationError(str(error)) from error
        components = product_tax_components(variant.product, resolver, config)
        included_rate = sum(
            (tax["rate"] for tax in components if tax["included"]), Decimal(0)
        )
        catalogue_price = money(variant.selling_price / (1 + included_rate / 100))
        default_price = (
            old.unit_price
            if old and old.variant_id == variant.pk
            else money(catalogue_price * exchange_rate)
        )
        price = row.get("unit_price", default_price)
        if (
            old
            and old.variant_id == variant.pk
            and price == old.unit_price
            and str(variant.pk) in base_lines
        ):
            base_unit_price = Decimal(base_lines[str(variant.pk)]["unit_price"])
        elif not (old and old.variant_id == variant.pk) and price == default_price:
            base_unit_price = catalogue_price
        else:
            base_unit_price = money(price / exchange_rate)
        discount = row.get(
            "discount",
            money(old.promotion_discount * row["quantity"] / old.quantity)
            if old and old.variant_id == variant.pk
            else Decimal(0),
        )
        if not config.order_edit_prices_enabled and (
            price != default_price
            or discount
            != (
                money(old.promotion_discount * row["quantity"] / old.quantity)
                if old and old.variant_id == variant.pk
                else 0
            )
        ):
            raise ValidationError("Manual price and discount editing is disabled.")
        subtotal = money(price * row["quantity"])
        coupon = (
            min(
                money(old.coupon_discount * row["quantity"] / old.quantity),
                old.coupon_discount,
            )
            if old and old.variant_id == variant.pk
            else Decimal(0)
        )
        if discount + coupon > subtotal:
            raise ValidationError("Discounts cannot exceed the merchandise subtotal.")
        net = subtotal - discount - coupon
        taxes = [
            {
                "code": tax["code"],
                "name": tax["name"],
                "rate": str(tax["rate"]),
                "included": tax["included"],
                "payer": tax.get("payer", "customer"),
                "amount": str(money(net * tax["rate"] / 100)),
            }
            for tax in components
        ]
        tax_amount = sum((Decimal(tax["amount"]) for tax in taxes), Decimal(0))
        result.append(
            {
                "id": str(old.pk)
                if old and old.variant_id == variant.pk
                else str(uuid4()),
                "variant": str(variant.pk),
                "product": str(variant.product_id),
                "quantity": str(row["quantity"]),
                "unit_price": str(price),
                "base_unit_price": str(base_unit_price),
                "subtotal": str(subtotal),
                "promotion_discount": str(discount),
                "coupon_discount": str(coupon),
                "tax_rate": str(sum((tax["rate"] for tax in components), Decimal(0))),
                "tax_amount": str(tax_amount),
                "tax_components": taxes,
                "total": str(net + tax_amount),
                "product_snapshot": _product_snapshot(variant.product),
                "variant_snapshot": _variant_snapshot(variant),
            }
        )
    return result


def reserve_edit_stock(row, part, lines):
    existing = defaultdict(Decimal)
    for item in part.items.select_related("inventory_reservation"):
        if item.inventory_reservation and item.inventory_reservation.status in (
            "active",
            "consumed",
        ):
            existing[str(item.variant_id)] += item.quantity
    targets = defaultdict(Decimal)
    for item in lines:
        targets[item["variant"]] += Decimal(item["quantity"])
    holds = []
    for variant_id in sorted(targets):
        inventory = get_object_or_404(
            Inventory.objects.select_for_update(),
            warehouse=part.warehouse,
            variant_id=variant_id,
        )
        delta = targets[variant_id] - existing[variant_id]
        if delta > 0:
            hold = reserve_inventory_for_checkout(
                inventory=inventory,
                quantity=delta,
                customer=part.order.user,
                idempotency_key=f"staff-hold-{row.pk}-{variant_id}",
                reference_id=str(row.pk),
                expires_at=None,
            )
            holds.append(str(hold.pk))
    row.stock_holds = holds
    row.save(update_fields=("stock_holds", "updated_at"))


def shipping_for_edit(part, lines, destination, data, config):
    if "shipping_total" in data:
        if (
            not config.order_edit_prices_enabled
            and data["shipping_total"] != part.shipping_total
        ):
            raise ValidationError("Manual delivery-charge editing is disabled.")
        return data["shipping_total"], None
    # Keep the original delivery agreement unless its inputs changed.
    old = {(str(item.variant_id), str(item.quantity)) for item in part.items.all()}
    if destination == part.delivery_address and old == {
        (line["variant"], line["quantity"]) for line in lines
    }:
        return part.shipping_total, None
    from apps.checkout.services.quote import _shipping_dimensions
    from apps.shipping.services.options import checkout_shipping_options
    from apps.shipping.services.provider_selector import NoShippingProviderAvailable

    items = [
        SimpleNamespace(
            variant=ProductVariant.objects.select_related("product__category").get(
                pk=line["variant"]
            ),
            quantity=Decimal(line["quantity"]),
        )
        for line in lines
    ]
    dimensions = _shipping_dimensions(items)
    if not dimensions.pop("requires_shipping"):
        return Decimal(0), None
    exchange_rate = order_exchange_rate(part.order)
    shipping_currency = part.order.pricing_snapshot.get("exchange", {}).get(
        "base_currency", part.order.currency
    )
    try:
        quote, _ = checkout_shipping_options(
            items=items,
            warehouse=part.warehouse,
            destination=destination,
            declared_value=money(
                sum((Decimal(line["total"]) for line in lines), Decimal(0))
                / exchange_rate
            ),
            currency=shipping_currency,
            cod=part.order.payment_method == "cod",
            **dimensions,
        )
    except NoShippingProviderAvailable as error:
        raise ValidationError(
            "No shipping option matches the revised order/address. "
            "Configure delivery before saving."
        ) from error
    if quote.currency.upper() != shipping_currency:
        raise ValidationError("The shipping quote currency does not match this order.")
    return money(quote.rate * exchange_rate), quote


@transaction.atomic
def prepare_edit(actor, part_id, data):
    initial = get_object_or_404(SellerOrder, pk=part_id)
    order, payment = lock_order(initial.order_id)
    part = (
        SellerOrder.objects.select_for_update(**row_lock_options())
        .select_related("order", "seller", "warehouse")
        .get(pk=part_id)
    )
    config = require_edit(actor, part)
    digest = hashlib.sha256(
        json.dumps(data, cls=DjangoJSONEncoder, sort_keys=True).encode()
    ).hexdigest()
    previous = OrderReduction.objects.filter(
        idempotency_key=data["idempotency_key"]
    ).first()
    if previous:
        if (
            previous.proposed.get("staff_fingerprint") != digest
            or previous.requested_by_id != actor.pk
        ):
            raise ValidationError("This edit key belongs to a different request.")
        return previous
    assert_editable(order, part, payment)
    if part.updated_at != data["base_updated_at"]:
        raise ValidationError("The order changed. Reload before saving another edit.")
    if not config.order_edit_address_enabled and (
        "address" in data or "billing_address" in data
    ):
        raise ValidationError("Order address editing is disabled.")
    destination = address_snapshot(data.get("address"), part.delivery_address)
    billing = address_snapshot(data.get("billing_address"), part.invoice_address)
    status = data.get("status", part.status)
    if not config.order_edit_status_enabled and status != part.status:
        raise ValidationError("Manual status editing is disabled.")
    if (
        not payment
        and order.payment_method != "cod"
        and status not in ("pending", "payment_pending", "payment_failed")
    ):
        raise ValidationError(
            "An unpaid online/offline order must remain payment pending."
        )
    if not payment and order.payment_method != "cod":
        status = "payment_pending"
    if payment or order.payment_method == "cod":
        if status not in ("confirmed", "processing", "packed"):
            raise ValidationError("Use a pre-dispatch status for a confirmed order.")
    lines = price_lines(part, data, config, destination)
    for line in lines:
        if (
            line["variant_snapshot"].get("requires_shipping")
            and part.warehouse.country_code.upper()
            != destination["country_code"].upper()
        ):
            variant = line["variant_snapshot"]
            if (
                not variant.get("hs_code")
                or not variant.get("country_of_origin")
                or any(
                    not variant.get(key) or Decimal(variant[key]) <= 0
                    for key in ("length", "width", "height")
                )
            ):
                raise ValidationError(
                    "International items need customs information and package "
                    "dimensions."
                )
    shipping, quote = shipping_for_edit(part, lines, destination, data, config)
    old_lines = list(part.items.all())
    shipping_discount = max(
        Decimal(0),
        part.discount_total
        - sum(
            (item.promotion_discount + item.coupon_discount for item in old_lines),
            Decimal(0),
        ),
    )
    shipping_discount = min(shipping_discount, shipping)
    total = (
        sum((Decimal(line["total"]) for line in lines), shipping) - shipping_discount
    )
    if total <= 0 or total > Decimal("999999999999.99"):
        raise ValidationError(
            "The revised order total must be positive and within supported limits."
        )
    new_total = order.grand_total - part.grand_total + total
    coupon = order.checkout_quote.cart.coupon
    overall_subtotal = (
        order.subtotal
        - part.merchandise_subtotal
        + sum((Decimal(line["subtotal"]) for line in lines), Decimal(0))
    )
    if (
        coupon
        and order.coupon_snapshot
        and overall_subtotal < coupon.minimum_order_amount
    ):
        raise ValidationError("The edited order no longer meets its coupon minimum.")
    row = OrderReduction.objects.create(
        order=order,
        requested_by=actor,
        reviewed_by=actor,
        reason=data["reason"],
        idempotency_key=data["idempotency_key"],
        before_snapshot=edit_snapshot(order),
        refund_amount=order.grand_total - new_total if payment else Decimal(0),
        proposed=plain(
            {
                "full_edit": True,
                "staff_fingerprint": digest,
                "seller_order": str(part.pk),
                "items": lines,
                "grand_total": str(new_total),
                "part_total": str(total),
                "shipping_total": str(shipping),
                "shipping_discount": str(shipping_discount),
                "shipping_quote": str(quote.pk) if quote else None,
                "address": destination,
                "billing_address": billing,
                "status": status,
                "extra_payment_method": "gateway",
                "gateway_extra_consent": False,
                "manual_reference": data.get("manual_reference", ""),
                "settlement_required": bool(payment),
            }
        ),
    )
    reserve_edit_stock(row, part, lines)
    freeze(
        order,
        "revision_pending",
        actor,
        f"Order edit awaiting reconciliation: {data['reason']}",
    )
    if row.refund_amount < 0:
        from datetime import timedelta

        row.status = "awaiting_payment"
        row.payment_deadline = timezone.now() + timedelta(
            minutes=config.extra_payment_timeout_minutes
        )
        row.save(update_fields=("status", "payment_deadline", "updated_at"))
    elif row.refund_amount > 0:
        if payment.provider.adapter_code == "internal_cash" and not data.get(
            "manual_reference"
        ):
            raise ValidationError(
                "Provide a completed cash/bank refund reference before "
                "reducing a paid cash order."
            )
        row.status = "refunding"
        row.save(update_fields=("status", "updated_at"))
    else:
        finalize_reduction(row.pk, actor)
        row.refresh_from_db()
    return row


def settle_edit_refund(row):
    if row.refund_amount <= 0 or row.status == "completed":
        return row
    payment = Payment.objects.get(order_id=row.order_id)
    try:
        refund, _ = create_refund(
            payment_id=payment.pk,
            amount=row.refund_amount,
            reason=row.reason[:255],
            idempotency_key=f"order-reduction-{row.pk}",
            actor=row.reviewed_by,
            manual_reference=row.proposed.get("manual_reference", ""),
        )
    except PaymentError:
        refund = Refund.objects.filter(
            idempotency_key=f"order-reduction-{row.pk}", payment=payment
        ).first()
    OrderReduction.objects.filter(pk=row.pk).exclude(status="completed").update(
        refund=refund, status="refund_pending" if refund else "manual_review"
    )
    if refund and refund.status == "processed":
        finalize_reduction(row.pk, row.reviewed_by)
    row.refresh_from_db()
    return row


def regenerate_invoice(part):
    from apps.billing.services import _next_number, build_invoice_data, issue_invoice

    existing = Invoice.objects.select_for_update().filter(seller_order=part).first()
    if not existing:
        issue_invoice(part)
        return
    address = part.delivery_address
    if (
        address.get("country_code", "").upper() != "IN"
        or part.warehouse.country_code.upper() != "IN"
    ):
        supply = "other"
    else:
        supply = (
            "intra_state"
            if is_intra_state(part.warehouse.state, address.get("state", ""))
            else "inter_state"
        )
    payload = build_invoice_data(part, supply)
    if existing.data.get("supplier"):
        payload["supplier"] = existing.data["supplier"]
    existing.financial_year, existing.number = _next_number(part.seller, timezone.now())
    existing.data = {**payload, "number": existing.number}
    existing.supply_type, existing.place_of_supply = supply, payload["place_of_supply"]
    for field, key in (
        ("taxable_total", "taxable"),
        ("cgst_total", "cgst"),
        ("sgst_total", "sgst"),
        ("igst_total", "igst"),
        ("tax_total", "tax"),
        ("shipping_total", "shipping"),
        ("grand_total", "grand_total"),
    ):
        setattr(existing, field, Decimal(payload["totals"][key]))
    existing.issued_at = timezone.now()
    existing.emailed_at, existing.email_attempts, existing.email_error = None, 0, ""
    existing.save()


def apply_staff_edit(row, actor):
    # Called inside finalize_reduction's transaction, after financial checks.
    order, payment = lock_order(row.order_id)
    if order.status != "revision_pending" or row.status in TERMINAL:
        raise ValidationError("The edit is no longer pending reconciliation.")
    proposed = row.proposed
    from .models import OrderEditCollection

    cod_due = OrderEditCollection.objects.filter(
        change=row, method="cod", status="pending"
    ).exists()
    if proposed["settlement_required"] and (
        not payment
        or (
            settled_amount(payment) != Decimal(proposed["grand_total"])
            and not (
                cod_due
                and settled_amount(payment) - row.refund_amount
                == Decimal(proposed["grand_total"])
            )
        )
    ):
        raise ValidationError("The verified funds do not match the revised total.")
    part = (
        SellerOrder.objects.select_for_update(**row_lock_options())
        .select_related("order__user", "seller", "warehouse")
        .get(pk=proposed["seller_order"], order=order)
    )
    if (
        part.shipments.exclude(status="cancelled").exists()
        or part.finance_ledger_entries.exists()
    ):
        raise ValidationError(
            "Fulfilment changed while the edit was awaiting settlement."
        )
    old_items = {
        str(item.pk): item
        for item in part.items.select_for_update(**row_lock_options()).select_related(
            "inventory_reservation__inventory"
        )
    }
    for item in old_items.values():
        old = item.inventory_reservation
        if not old:
            raise ValidationError("An original inventory allocation is missing.")
        if old.status == "consumed":
            adjust_inventory(
                warehouse=old.inventory.warehouse,
                variant=item.variant,
                actor=part.seller,
                deltas={"on_hand_quantity": old.quantity},
                reference=order.order_number,
                note="Restore allocation before staff order edit",
                idempotency_key=f"edit-restore-{row.pk}-{item.pk}",
            )
        elif old.status == "active":
            release_order_reservation(reservation=old)
        elif order.payment_method == "cod" or payment:
            raise ValidationError(
                "An original inventory allocation changed. Review this order first."
            )
    for hold in InventoryReservation.objects.select_for_update().filter(
        pk__in=row.stock_holds, status="active"
    ):
        release_order_reservation(reservation=hold)
    target_ids = {line["id"] for line in proposed["items"]}
    OrderItem.all_objects.filter(
        pk__in=[pk for pk in old_items if pk not in target_ids]
    ).update(is_removed=True)
    consume = proposed["settlement_required"] or order.payment_method == "cod"
    from datetime import timedelta

    for line in proposed["items"]:
        item = old_items.get(line["id"]) or OrderItem(id=line["id"], seller_order=part)
        for field in (
            "quantity",
            "unit_price",
            "subtotal",
            "promotion_discount",
            "coupon_discount",
            "tax_rate",
            "tax_amount",
            "total",
        ):
            setattr(item, field, Decimal(line[field]))
        item.product_id, item.variant_id = line["product"], line["variant"]
        item.product_snapshot, item.variant_snapshot, item.tax_components = (
            line["product_snapshot"],
            line["variant_snapshot"],
            line["tax_components"],
        )
        item.is_removed = False
        inventory = Inventory.objects.select_for_update().get(
            warehouse=part.warehouse, variant_id=item.variant_id
        )
        reservation = reserve_inventory_for_checkout(
            inventory=inventory,
            quantity=item.quantity,
            customer=order.user,
            idempotency_key=f"edit-final-{row.pk}-{item.pk}",
            reference_id=str(item.pk),
            expires_at=None
            if consume
            else timezone.now()
            + timedelta(minutes=business_settings().pending_order_timeout_minutes),
        )
        if consume:
            consume_reservation(reservation=reservation, actor=part.seller)
        item.inventory_reservation = reservation
        item.save()
    part.address_snapshot, part.billing_address_snapshot = (
        proposed["address"],
        proposed["billing_address"],
    )
    part.shipping_total = Decimal(proposed["shipping_total"])
    part.merchandise_subtotal = sum(
        (Decimal(line["subtotal"]) for line in proposed["items"]), Decimal(0)
    )
    part.tax_total = sum(
        (Decimal(line["tax_amount"]) for line in proposed["items"]), Decimal(0)
    )
    part.discount_total = sum(
        (
            Decimal(line["promotion_discount"]) + Decimal(line["coupon_discount"])
            for line in proposed["items"]
        ),
        Decimal(proposed["shipping_discount"]),
    )
    part.grand_total = Decimal(proposed["part_total"])
    part.shipping_quote_id = proposed.get("shipping_quote")
    if part.shipping_quote_id:
        quote = part.shipping_quote
        part.shipping_provider_snapshot = {
            "id": str(quote.provider_id),
            "code": quote.provider.code,
            "name": quote.provider.name,
            "rate": str(quote.rate),
            "currency": quote.currency,
        }
    else:
        part.shipping_provider_snapshot = {
            **part.shipping_provider_snapshot,
            "rate": str(part.shipping_total),
            "staff_edited": True,
        }
    part.status = proposed["status"]
    part.save()
    before_parts = {
        str(entry["id"]): entry for entry in row.before_snapshot.get("parts", [])
    }
    for other in order.seller_orders.select_for_update().exclude(pk=part.pk):
        other.status = before_parts[str(other.pk)]["status"]
        other.save(update_fields=("status", "updated_at"))
    parts = list(order.seller_orders.all())
    for field, part_field in (
        ("subtotal", "merchandise_subtotal"),
        ("discount_total", "discount_total"),
        ("tax_total", "tax_total"),
        ("shipping_total", "shipping_total"),
        ("grand_total", "grand_total"),
    ):
        setattr(
            order,
            field,
            sum((getattr(value, part_field) for value in parts), Decimal(0)),
        )
    if order.grand_total != Decimal(proposed["grand_total"]):
        raise ValidationError("The seller totals no longer match the approved edit.")
    if len(parts) == 1:
        order.address_snapshot, order.billing_address_snapshot = (
            part.address_snapshot,
            part.billing_address_snapshot,
        )
    statuses = {entry.status for entry in parts}
    order.status = (
        next(iter(statuses))
        if len(statuses) == 1
        else (
            "processing"
            if statuses.intersection({"processing", "packed", "shipped", "delivered"})
            else "confirmed"
        )
    )
    snapshot = deepcopy(order.pricing_snapshot)
    snapshot["staff_edit"] = str(row.pk)
    snapshot["lines"] = [
        {
            "item_id": str(item.pk),
            "variant_id": str(item.variant_id),
            "quantity": str(item.quantity),
            "unit_price": str(item.unit_price),
            "subtotal": str(item.subtotal),
            "promotion_discount": str(item.promotion_discount),
            "coupon_discount": str(item.coupon_discount),
            "tax": str(item.tax_amount),
            "tax_rate": str(item.tax_rate),
            "tax_components": item.tax_components,
            "total": str(item.total),
            "applied_promotions": [],
        }
        for item in OrderItem.objects.filter(seller_order__order=order)
    ]
    for key, field in (("subtotal", "subtotal"), ("tax", "tax_total")):
        snapshot[key] = str(getattr(order, field))
    snapshot["item_discount"] = str(
        sum(
            (
                item.promotion_discount
                for item in OrderItem.objects.filter(seller_order__order=order)
            ),
            Decimal(0),
        )
    )
    snapshot["coupon_discount"] = str(
        sum(
            (
                item.coupon_discount
                for item in OrderItem.objects.filter(seller_order__order=order)
            ),
            Decimal(0),
        )
    )
    snapshot["total_discount"] = str(
        Decimal(snapshot["item_discount"]) + Decimal(snapshot["coupon_discount"])
    )
    snapshot["grand_total"] = str(
        order.subtotal - Decimal(snapshot["total_discount"]) + order.tax_total
    )
    if snapshot.get("shipping_coupon"):
        snapshot["shipping_coupon"]["sellers"][str(part.seller_id)] = proposed[
            "shipping_discount"
        ]
        snapshot["shipping_coupon"]["total"] = str(
            sum(
                (
                    Decimal(value)
                    for value in snapshot["shipping_coupon"]["sellers"].values()
                ),
                Decimal(0),
            )
        )
    update_base_pricing(order, snapshot, proposed["items"])
    order.pricing_snapshot = snapshot
    order.save()
    regenerate_invoice(part)
    OrderStatusHistory.objects.create(
        order=order,
        seller_order=part,
        status=part.status,
        actor=actor,
        note=f"Staff order edit: {row.reason}",
    )
    OrderStatusHistory.objects.create(
        order=order,
        status=order.status,
        actor=actor,
        note="Order totals, invoice and stock reconciled after staff edit.",
    )
    row.status = "completed"
    row.save(update_fields=("status", "updated_at"))
    return row


class StaffOrderEditView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = EditSerializer
    admin_only = False

    def get_permissions(self):
        return [IsAdmin()] if self.admin_only else super().get_permissions()

    def scoped_part(self, request, part_id):
        qs = SellerOrder.objects.select_related("order", "seller", "warehouse")
        if not IsAdmin().has_permission(request, self):
            qs = qs.filter(seller=request.user)
        return get_object_or_404(qs, pk=part_id)

    def get(self, request, part_id):
        if (
            set(request.query_params) - {"search"}
            or len(request.query_params.get("search", "")) > 120
        ):
            raise ValidationError(
                "Only a search query of up to 120 characters is supported."
            )
        part = self.scoped_part(request, part_id)
        config = require_edit(request.user, part)
        exchange_rate = order_exchange_rate(part.order)
        old = list(part.items.all())
        choices = (
            ProductVariant.objects.filter(
                product__seller=part.seller, product__status="approved", is_active=True
            )
            .filter(inventory_balances__warehouse=part.warehouse)
            .select_related("product")
            .distinct()
            .order_by("product__name", "sku")
        )
        search = request.query_params.get("search", "").strip()
        if search:
            from django.db.models import Q

            choices = choices.filter(
                Q(product__name__icontains=search) | Q(sku__icontains=search)
            )
        return Response(
            {
                "seller_order": str(part.pk),
                "order": str(part.order_id),
                "currency": part.order.currency,
                "status": part.status,
                "updated_at": part.updated_at,
                "address": part.delivery_address,
                "billing_address": part.invoice_address,
                "shipping_total": part.shipping_total,
                "payment_method": part.order.payment_method,
                "paid": Payment.objects.filter(
                    order=part.order, status__in=("captured", "partially_refunded")
                ).exists(),
                "editable": part.status in EDITABLE
                and not part.shipments.exclude(status="cancelled").exists()
                and not part.finance_ledger_entries.exists(),
                "items": [
                    {
                        "order_item": str(item.pk),
                        "variant": str(item.variant_id),
                        "name": item.product_snapshot.get("name", "Product"),
                        "sku": item.variant_snapshot.get("sku", ""),
                        "quantity": str(item.quantity),
                        "unit_price": str(item.unit_price),
                        "discount": str(item.promotion_discount),
                    }
                    for item in old
                ],
                "choices": [
                    {
                        "id": str(item.pk),
                        "name": item.product.name,
                        "sku": item.sku,
                        "price": str(money(item.selling_price * exchange_rate)),
                    }
                    for item in choices[:100]
                ],
                "controls": {
                    "address": config.order_edit_address_enabled,
                    "prices": config.order_edit_prices_enabled,
                    "status": config.order_edit_status_enabled,
                },
                "history": StaffChangeSerializer(
                    OrderReduction.objects.filter(
                        order=part.order, proposed__seller_order=str(part.pk)
                    )
                    .select_related("gateway_charge")
                    .order_by("-created_at")[:20],
                    many=True,
                    context={"request": request},
                ).data,
            }
        )

    def post(self, request, part_id):
        self.scoped_part(request, part_id)
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        try:
            row = prepare_edit(request.user, part_id, form.validated_data)
            row = settle_edit_refund(row)
        except (InventoryError, CartError) as error:
            raise ValidationError(str(error)) from error
        return Response(
            StaffChangeSerializer(row, context={"request": request}).data,
            status=202 if row.status != "completed" else 200,
        )


class StaffChangeSerializer(ReductionSerializer):
    def to_representation(self, row):
        data = super().to_representation(row)
        request = self.context.get("request")
        admin = request and IsAdmin().has_permission(request, self)
        if not admin:
            part_id = row.proposed.get("seller_order")
            data["before_snapshot"] = {
                "invoices": [
                    invoice
                    for invoice in row.before_snapshot.get("invoices", [])
                    if str(invoice.get("seller_order")) == part_id
                ]
            }
            data["proposed"] = {
                key: value
                for key, value in data["proposed"].items()
                if key not in {"grand_total", "staff_fingerprint", "manual_reference"}
            }
            data.pop("stock_holds", None)
        return data


class StaffChangeViewSet(
    OriginalInvoiceMixin, EnvelopeMixin, mixins.RetrieveModelMixin, GenericViewSet
):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = StaffChangeSerializer
    admin_only = False

    def get_permissions(self):
        return [IsAdmin()] if self.admin_only else super().get_permissions()

    def get_queryset(self):
        qs = OrderReduction.objects.filter(proposed__full_edit=True).select_related(
            "gateway_charge", "refund"
        )
        if not IsAdmin().has_permission(self.request, self):
            part_ids = [
                str(value)
                for value in SellerOrder.objects.filter(
                    seller=self.request.user
                ).values_list("pk", flat=True)
            ]
            qs = qs.filter(proposed__seller_order__in=part_ids)
        return qs

    @action(detail=True, methods=("post",))
    def finalize(self, request, pk=None, **kwargs):
        class EmptySerializer(serializers.Serializer):
            pass

        form = EmptySerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = self.get_object()
        if row.refund_amount > 0:
            row = settle_edit_refund(row)
        else:
            row = finalize_reduction(row.pk, request.user)
        return Response(self.get_serializer(row).data)


class AdminStaffChangeViewSet(StaffChangeViewSet):
    admin_only = True


class RecoveryAdminView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsAdmin,)
    serializer_class = serializers.Serializer

    def post(self, request):
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        from .order_recovery import recover_orders

        return Response(recover_orders(limit=100, scheduled=False))
