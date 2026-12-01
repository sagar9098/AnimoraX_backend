from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.orders.models import OrderStatus
from apps.payments.models import Payment, PaymentProvider
from apps.payments.providers.base import BasePaymentProviderAdapter, RefundResult
from apps.storefront.currency import get_store_currency

from .models import Wallet, WalletEntry
from .policies import business_settings, require_feature


@transaction.atomic
def wallet_change(
    *,
    user,
    currency,
    amount=Decimal("0"),
    points=0,
    kind,
    reference,
    reason,
    actor=None,
    order=None,
):
    wallet, _ = Wallet.objects.get_or_create(user=user, currency=currency)
    wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)
    previous = WalletEntry.objects.filter(reference=reference).first()
    amount = Decimal(amount).quantize(Decimal("0.01"))
    if previous:
        if (
            previous.wallet_id != wallet.id
            or previous.amount != amount
            or previous.points_delta != points
        ):
            raise ValidationError(
                "The transaction key was already used for a different operation."
            )
        return previous
    if wallet.balance + amount < 0 or wallet.points + points < 0:
        raise ValidationError("Insufficient wallet balance or reward points.")
    wallet.balance += amount
    wallet.points += points
    wallet.save(update_fields=("balance", "points", "updated_at"))
    return WalletEntry.objects.create(
        wallet=wallet,
        amount=amount,
        points_delta=points,
        balance_after=wallet.balance,
        points_after=wallet.points,
        kind=kind,
        reference=reference,
        reason=reason,
        actor=actor,
        order=order,
    )


def pay_order_from_wallet(order):
    require_feature("wallet_enabled")
    wallet_change(
        user=order.user,
        currency=order.currency,
        amount=-order.grand_total,
        kind="purchase",
        reference=f"order-payment-{order.id}",
        reason=f"Payment for {order.order_number}",
        order=order,
    )
    provider, _ = PaymentProvider.objects.get_or_create(
        code="internal-wallet",
        defaults={
            "name": "Customer wallet",
            "adapter_code": "wallet",
            "is_active": False,
            "key_secret_env_var": "INTERNAL_WALLET_NOT_EXTERNAL",
            "webhook_secret_env_var": "INTERNAL_WALLET_NOT_EXTERNAL",
        },
    )
    Payment.objects.create(
        order=order,
        provider=provider,
        status="captured",
        amount=order.grand_total,
        currency=order.currency,
        provider_order_id=str(order.id),
        provider_payment_id=str(order.id),
        idempotency_key=f"wallet-payment-{order.id}",
        paid_at=timezone.now(),
    )


def redeem_points(*, user, points, reference):
    require_feature("wallet_enabled")
    require_feature("loyalty_enabled")
    config = business_settings()
    if points < config.loyalty_minimum_redeem:
        raise ValidationError(
            f"Redeem at least {config.loyalty_minimum_redeem} points."
        )
    credit = (Decimal(points) / config.loyalty_points_per_credit).quantize(
        Decimal("0.01")
    )
    if credit <= 0:
        raise ValidationError("The reward conversion must produce a positive credit.")
    return wallet_change(
        user=user,
        currency=get_store_currency(),
        amount=credit,
        points=-points,
        kind="redemption",
        reference=f"redeem-{user.id}-{reference}",
        reason="Reward points converted to wallet credit",
    )


def reward_delivered_order(order):
    config = business_settings()
    if order.status != OrderStatus.DELIVERED or not config.loyalty_enabled:
        return
    if WalletEntry.objects.filter(reference=f"reward-order-{order.id}").exists():
        return
    snapshot = order.pricing_snapshot.get("base_pricing", order.pricing_snapshot)
    base = Decimal(snapshot.get("subtotal", order.subtotal)) - Decimal(
        snapshot.get("total_discount", order.discount_total)
    )
    points = max(0, int(base * config.loyalty_points_per_currency))
    if points:
        wallet_change(
            user=order.user,
            currency=get_store_currency(),
            points=points,
            kind="loyalty",
            reference=f"reward-order-{order.id}",
            reason=f"Reward for {order.order_number}",
            order=order,
        )


def cancel_wallet_payment(order):
    if order.payment_method != "wallet":
        return
    wallet_change(
        user=order.user,
        currency=order.currency,
        amount=order.grand_total,
        kind="cancellation",
        reference=f"wallet-cancel-{order.id}",
        reason=f"Cancelled {order.order_number}",
        order=order,
    )


class WalletPaymentAdapter(BasePaymentProviderAdapter):
    def create_refund(self, provider, payment, refund):
        wallet_change(
            user=payment.order.user,
            currency=refund.currency,
            amount=refund.amount,
            kind="refund",
            reference=f"wallet-refund-{refund.id}",
            reason=refund.reason or "Order refund",
            order=payment.order,
        )
        return RefundResult(str(refund.id), refund.amount, refund.currency, "processed")


class ManualPayoutAdapter(BasePaymentProviderAdapter):
    def create_refund(self, provider, payment, refund):
        from apps.payments.providers.base import PaymentProviderError

        if not refund.manual_reference:
            raise PaymentProviderError("manual_payout_reference_required")
        return RefundResult(
            refund.manual_reference, refund.amount, refund.currency, "processed"
        )
