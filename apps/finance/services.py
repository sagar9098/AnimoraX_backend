from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.orders.models import OrderStatus, SellerOrder
from apps.returns.models import ReturnRequest
from apps.storefront.currency import get_store_currency

from .models import (
    CommissionRule,
    SellerLedgerEntry,
    Settlement,
    SettlementHistory,
    SettlementLine,
)

MONEY = Decimal("0.01")


class FinanceError(Exception):
    pass


class FinanceConflict(FinanceError):
    pass


def _active_rules(at):
    return CommissionRule.objects.filter(
        is_active=True,
        effective_from__lte=at,
    ).filter(Q(effective_until__isnull=True) | Q(effective_until__gt=at))


def _rule_for(*, seller, category, at):
    rules = _active_rules(at)
    return (
        rules.filter(scope=CommissionRule.Scope.SELLER, seller=seller).first()
        or rules.filter(scope=CommissionRule.Scope.CATEGORY, category=category).first()
        or rules.filter(scope=CommissionRule.Scope.GLOBAL).first()
    )


def record_sale(*, seller_order):
    key = f"sale:{seller_order.id}"
    existing = SellerLedgerEntry.objects.filter(idempotency_key=key).first()
    if existing:
        return existing, False
    if seller_order.status not in {
        OrderStatus.DELIVERED,
        OrderStatus.PARTIALLY_REFUNDED,
        OrderStatus.REFUNDED,
    }:
        raise FinanceConflict("Only delivered seller orders generate earnings.")
    commission = Decimal("0.00")
    commission_base = Decimal("0.00")
    rule_snapshot = []
    for item in seller_order.items.select_related("product__category"):
        base = item.subtotal - item.promotion_discount - item.coupon_discount
        rule = _rule_for(
            seller=seller_order.seller,
            category=item.product.category if item.product_id else None,
            at=seller_order.created_at,
        )
        rate = rule.rate if rule else Decimal("0.00")
        item_commission = (base * rate / Decimal("100")).quantize(
            MONEY, rounding=ROUND_HALF_UP
        )
        commission_base += base
        commission += item_commission
        rule_snapshot.append(
            {
                "order_item": str(item.id),
                "rule": str(rule.id) if rule else None,
                "rate": str(rate),
                "base": str(base),
                "commission": str(item_commission),
            }
        )
    platform_coupon_credit = (
        sum(
            (item.coupon_discount for item in seller_order.items.all()), Decimal("0.00")
        )
        if seller_order.order.coupon_snapshot.get("cost_bearer") == "platform"
        else Decimal("0.00")
    )
    if seller_order.order.coupon_snapshot.get("cost_bearer") == "platform":
        platform_coupon_credit += Decimal(
            seller_order.order.coupon_snapshot.get("shipping_discount", {})
            .get("sellers", {})
            .get(str(seller_order.seller_id), "0")
        )
    gross = seller_order.grand_total + platform_coupon_credit
    net = gross - commission
    effective_rate = (
        (commission * Decimal("100") / commission_base).quantize(
            MONEY, rounding=ROUND_HALF_UP
        )
        if commission_base
        else Decimal("0.00")
    )
    try:
        entry = SellerLedgerEntry.objects.create(
            seller=seller_order.seller,
            seller_order=seller_order,
            entry_type=SellerLedgerEntry.EntryType.SALE,
            idempotency_key=key,
            currency=seller_order.order.currency,
            gross_amount=gross,
            tax_amount=seller_order.tax_total,
            commission_amount=commission,
            net_amount=net,
            commission_rate=effective_rate,
            description=f"Sale {seller_order.seller_order_number}",
            metadata={
                "rules": rule_snapshot,
                "platform_coupon_credit": str(platform_coupon_credit),
            },
            occurred_at=seller_order.updated_at,
        )
    except IntegrityError:
        return SellerLedgerEntry.objects.get(idempotency_key=key), False
    return entry, True


@transaction.atomic
def record_return_refund(*, return_request):
    SellerOrder.objects.select_for_update().get(pk=return_request.seller_order_id)
    key = f"return-refund:{return_request.id}"
    existing = SellerLedgerEntry.objects.filter(idempotency_key=key).first()
    if existing:
        return existing, False
    if (
        return_request.status != ReturnRequest.Status.COMPLETED
        or not return_request.refund_id
    ):
        raise FinanceConflict("Only completed refunded returns affect earnings.")
    sale, _ = record_sale(seller_order=return_request.seller_order)
    refund_total = return_request.items.aggregate(total=Sum("refund_amount"))["total"]
    from apps.returns.models import ReturnItem

    tax_total = Decimal("0.00")
    coupon_reversal = Decimal("0.00")
    commission_reversal = Decimal("0.00")
    rules = {row["order_item"]: row for row in sale.metadata.get("rules", [])}
    for returned in return_request.items.select_related("order_item"):
        item = returned.order_item
        prior = ReturnItem.objects.filter(
            order_item=item, return_request__finance_ledger_entries__entry_type="refund"
        ).exclude(return_request=return_request).aggregate(total=Sum("quantity"))[
            "total"
        ] or Decimal(0)
        current = min(item.quantity, prior + returned.quantity)

        def difference(amount, current=current, prior=prior, quantity=item.quantity):
            amount = Decimal(amount)
            return (amount * current / quantity).quantize(
                MONEY, rounding=ROUND_HALF_UP
            ) - (amount * prior / quantity).quantize(MONEY, rounding=ROUND_HALF_UP)

        tax_total += difference(item.tax_amount)
        commission_reversal += difference(
            rules.get(str(item.pk), {}).get("commission", "0")
        )
        if (
            return_request.seller_order.order.coupon_snapshot.get("cost_bearer")
            == "platform"
        ):
            coupon_reversal += difference(item.coupon_discount)
    gross_reversal = refund_total + coupon_reversal
    net_reversal = gross_reversal - commission_reversal
    try:
        entry = SellerLedgerEntry.objects.create(
            seller=return_request.seller_order.seller,
            seller_order=return_request.seller_order,
            return_request=return_request,
            entry_type=SellerLedgerEntry.EntryType.REFUND,
            idempotency_key=key,
            currency=return_request.refund.currency,
            gross_amount=-gross_reversal,
            tax_amount=-tax_total,
            commission_amount=-commission_reversal,
            net_amount=-net_reversal,
            commission_rate=sale.commission_rate,
            description=f"Return refund {return_request.id}",
            metadata={
                "refund": str(return_request.refund_id),
                "platform_coupon_reversal": str(coupon_reversal),
            },
            occurred_at=return_request.completed_at,
        )
    except IntegrityError:
        return SellerLedgerEntry.objects.get(idempotency_key=key), False
    return entry, True


def reconcile_finance():
    created = 0
    eligible_statuses = (
        OrderStatus.DELIVERED,
        OrderStatus.PARTIALLY_REFUNDED,
        OrderStatus.REFUNDED,
    )
    for seller_order in SellerOrder.objects.filter(
        status__in=eligible_statuses
    ).select_related("seller", "order"):
        _, was_created = record_sale(seller_order=seller_order)
        created += int(was_created)
    for request in ReturnRequest.objects.filter(
        status=ReturnRequest.Status.COMPLETED,
        refund__isnull=False,
    ).select_related("seller_order__seller", "refund"):
        _, was_created = record_return_refund(return_request=request)
        created += int(was_created)
    return created


def create_adjustment(
    *, seller, amount, entry_type, description, idempotency_key, actor, currency=None
):
    amount = Decimal(amount).quantize(MONEY)
    if entry_type == SellerLedgerEntry.EntryType.PENALTY:
        amount = -abs(amount)
    elif entry_type != SellerLedgerEntry.EntryType.ADJUSTMENT:
        raise FinanceConflict("Use adjustment or penalty entry type.")
    if amount == 0:
        raise FinanceConflict("A finance adjustment cannot be zero.")
    try:
        return SellerLedgerEntry.objects.create(
            seller=seller,
            entry_type=entry_type,
            idempotency_key=idempotency_key,
            currency=currency or get_store_currency(),
            net_amount=amount,
            description=description,
            actor=actor,
            occurred_at=timezone.now(),
        ), True
    except IntegrityError:
        existing = SellerLedgerEntry.objects.get(idempotency_key=idempotency_key)
        if existing.seller_id != seller.id:
            raise FinanceConflict(
                "The idempotency key belongs to another seller."
            ) from None
        return existing, False


def create_settlement(
    *,
    seller,
    period_start,
    period_end,
    idempotency_key,
    actor,
    currency=None,
    requested_amount=None,
):
    from apps.accounts.models import User

    if period_end < period_start:
        raise FinanceConflict("Settlement period is invalid.")
    with transaction.atomic():
        User.objects.select_for_update().get(pk=seller.id)
        existing = Settlement.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            if existing.seller_id != seller.id:
                raise FinanceConflict("The settlement key belongs to another seller.")
            return existing, False
        entries = list(
            SellerLedgerEntry.objects.select_for_update()
            .filter(
                seller=seller,
                currency=currency or get_store_currency(),
                occurred_at__gte=period_start,
                occurred_at__lte=period_end,
            )
            .order_by("occurred_at")
        )
        balances = []
        for entry in entries:
            allocated = entry.settlement_lines.exclude(
                settlement__status="failed"
            ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
            remaining = entry.net_amount - allocated
            if remaining:
                balances.append((entry, remaining))
        available = sum((value for _, value in balances), Decimal("0"))
        amount = (
            Decimal(requested_amount).quantize(MONEY)
            if requested_amount is not None
            else available
        )
        if amount <= 0 or amount > available:
            raise FinanceConflict("No sufficient positive unsettled balance exists.")
        settlement = Settlement.objects.create(
            seller=seller,
            idempotency_key=idempotency_key,
            currency=currency or get_store_currency(),
            amount=amount,
            period_start=period_start,
            period_end=period_end,
            created_by=actor,
        )
        needed = amount
        allocations = []
        # Account for negative adjustments before allocating positive earnings.
        for entry, balance in sorted(balances, key=lambda pair: pair[1] >= 0):
            if balance < 0:
                allocation = balance
            elif needed > 0:
                allocation = min(balance, needed)
            else:
                continue
            allocations.append(
                SettlementLine(
                    settlement=settlement, ledger_entry=entry, amount=allocation
                )
            )
            needed -= allocation
        if needed != 0:
            raise FinanceConflict("Settlement allocation did not reconcile.")
        SettlementLine.objects.bulk_create(allocations)
        SettlementHistory.objects.create(
            settlement=settlement,
            status=settlement.status,
            actor=actor,
            note="Settlement reserved from available ledger balances.",
        )
        return settlement, True


def transition_settlement(
    *, settlement, status, actor, payout_reference="", failure_code="", note=""
):
    with transaction.atomic():
        locked = Settlement.objects.select_for_update().get(pk=settlement.pk)
        allowed = {
            Settlement.Status.DRAFT: {
                Settlement.Status.APPROVED,
                Settlement.Status.FAILED,
            },
            Settlement.Status.APPROVED: {
                Settlement.Status.PAID,
                Settlement.Status.FAILED,
            },
        }
        if status not in allowed.get(locked.status, set()):
            raise FinanceConflict("The settlement transition is not allowed.")
        if status == Settlement.Status.PAID and not payout_reference:
            raise FinanceConflict("Paid settlements require a payout reference.")
        if status == Settlement.Status.FAILED and not failure_code:
            raise FinanceConflict("Failed settlements require a safe failure code.")
        locked.status = status
        locked.payout_reference = payout_reference
        locked.failure_code = failure_code
        if status == Settlement.Status.APPROVED:
            locked.approved_at = timezone.now()
        if status == Settlement.Status.PAID:
            locked.paid_at = timezone.now()
        locked.save()
        SettlementHistory.objects.create(
            settlement=locked, status=status, actor=actor, note=note
        )
        return locked


def seller_report(*, seller, start=None, end=None, currency=None, report_currency=None):
    # Preserve the existing currency filter for API consumers. Display conversion
    # is explicit and never rewrites ledger amounts or settlement currencies.
    entries = SellerLedgerEntry.objects.filter(seller=seller)
    if currency or not report_currency:
        entries = entries.filter(currency=currency or get_store_currency())
    if start:
        entries = entries.filter(occurred_at__gte=start)
    if end:
        entries = entries.filter(occurred_at__lte=end)
    fields = ("gross", "tax", "commission", "net")
    amounts = {key: Sum(f"{key}_amount") for key in fields}
    if not report_currency:
        totals = entries.aggregate(**amounts)
        summary = {key: value or Decimal("0.00") for key, value in totals.items()}
        return {**summary, "currency": currency or get_store_currency()}, entries

    from apps.marketplace.models import CurrencyRate, CurrencyConversionSettings

    base = get_store_currency()
    conversion = CurrencyConversionSettings.objects.filter(pk=1).first()
    if report_currency != base and conversion and not conversion.enabled:
        raise FinanceError("Currency conversion is disabled by the administrator.")
    rates = {
        (rate.base_currency, rate.code): rate.rate
        for rate in CurrencyRate.objects.filter(is_active=True, rate__gt=0)
    }

    def conversion_rate(source, target):
        if source == target:
            return Decimal(1)
        if (source, target) in rates:
            return rates[source, target]
        if (target, source) in rates:
            return Decimal(1) / rates[target, source]
        # Cross-currency reports use the store's configured base, not a guessed rate.
        if source != base and target != base:
            return conversion_rate(source, base) * conversion_rate(base, target)
        raise FinanceError(
            f"No active exchange rate for {source} to {target}. "
            "Ask an administrator to configure it in Business tools > currencies."
        )

    if report_currency != base:
        conversion_rate(base, report_currency)
    summary = {key: Decimal("0.00") for key in fields}
    for group in entries.order_by().values("currency").annotate(**amounts):
        rate = conversion_rate(group["currency"], report_currency)
        for key in fields:
            summary[key] += (group[key] or Decimal("0.00")) * rate
    summary = {
        key: value.quantize(MONEY, rounding=ROUND_HALF_UP)
        for key, value in summary.items()
    }
    return {**summary, "currency": report_currency}, entries
