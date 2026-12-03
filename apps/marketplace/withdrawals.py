from datetime import UTC, datetime

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.finance.services import (
    FinanceConflict,
    create_settlement,
    transition_settlement,
)
from apps.storefront.currency import get_store_currency

from .models import WithdrawalRequest
from .policies import business_settings


@transaction.atomic
def request_withdrawal(
    *,
    seller,
    amount,
    method,
    account_details,
    idempotency_key,
    payment_details=None,
    currency=None,
):
    from apps.accounts.models import User

    User.objects.select_for_update().get(pk=seller.pk)
    from .payment_fields import validate_payment_details

    base_currency = get_store_currency()
    currency = currency or base_currency
    from .models import CurrencyRate

    minimum = business_settings().minimum_withdrawal
    if currency != base_currency:
        rate = CurrencyRate.objects.filter(
            base_currency=base_currency, code=currency, is_active=True
        ).first()
        if not rate:
            raise ValidationError("Unsupported payout currency.")
        minimum *= rate.rate
    details = validate_payment_details(method.field_schema, payment_details or {})
    existing = WithdrawalRequest.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if (
            existing.seller_id != seller.id
            or existing.amount != amount
            or existing.method_id != method.id
            or existing.payment_details != details
            or existing.currency != currency
            or existing.account_details != account_details
        ):
            raise ValidationError("This withdrawal key was already used.")
        return existing
    if amount < minimum or not method.is_active:
        raise ValidationError(
            "Choose an active method and meet the minimum withdrawal amount."
        )
    try:
        settlement, _ = create_settlement(
            seller=seller,
            requested_amount=amount,
            period_start=datetime(1970, 1, 1, tzinfo=UTC),
            period_end=timezone.now(),
            idempotency_key=f"withdraw-{idempotency_key}",
            actor=seller,
            currency=currency,
        )
    except FinanceConflict as error:
        raise ValidationError(str(error)) from error
    return WithdrawalRequest.objects.create(
        seller=seller,
        method=method,
        amount=amount,
        account_details=account_details,
        idempotency_key=idempotency_key,
        currency=currency,
        settlement=settlement,
        payment_details=details,
        method_snapshot=method.field_schema,
    )


@transaction.atomic
def review_withdrawal(*, withdrawal, actor, status, note, payment_reference=""):
    withdrawal = WithdrawalRequest.objects.select_for_update().get(pk=withdrawal.id)
    if withdrawal.status == status:
        return withdrawal
    allowed = {"pending": {"approved", "rejected"}, "approved": {"paid", "rejected"}}
    if status not in allowed.get(withdrawal.status, set()):
        raise ValidationError("This withdrawal transition is not allowed.")
    try:
        transition_settlement(
            settlement=withdrawal.settlement,
            status={"approved": "approved", "paid": "paid", "rejected": "failed"}[
                status
            ],
            actor=actor,
            note=note,
            payout_reference=payment_reference,
            failure_code="withdrawal_rejected" if status == "rejected" else "",
        )
    except FinanceConflict as error:
        raise ValidationError(str(error)) from error
    withdrawal.status = status
    withdrawal.admin_note = note
    withdrawal.payment_reference = payment_reference
    withdrawal.save()
    return withdrawal
