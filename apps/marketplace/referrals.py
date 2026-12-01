from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.orders.models import Order
from apps.storefront.currency import get_store_currency

from .models import Referral
from .policies import business_settings
from .wallets import wallet_change


def attach_referral(*, customer, referrer_id):
    config = business_settings()
    if not config.referral_enabled:
        raise ValidationError("Referral rewards are currently disabled.")
    if (
        customer.id == referrer_id
        or not User.objects.filter(pk=referrer_id, is_active=True).exists()
    ):
        raise ValidationError("Choose a valid referral code from another customer.")
    if Order.objects.filter(user=customer).exists():
        raise ValidationError("Referral codes must be applied before your first order.")
    with transaction.atomic():
        User.objects.select_for_update().get(pk=customer.pk)
        referral, created = Referral.objects.get_or_create(
            customer=customer,
            defaults={
                "referrer_id": referrer_id,
                "discount_type": config.referral_customer_discount_type,
                "discount_value": config.referral_customer_discount_value,
                "discount_expires_at": timezone.now()
                + timedelta(days=config.referral_customer_discount_days),
            },
        )
        if not created and referral.referrer_id != referrer_id:
            raise ValidationError("Your referral has already been linked.")
    return referral


def apply_customer_referral_discount(cart, lines):
    """Allocate the first-order incentive before coupons and tax, in cents."""
    if not cart.user_id or not business_settings().referral_enabled:
        return Decimal("0.00")
    referral = Referral.objects.filter(
        customer_id=cart.user_id,
        discount_order__isnull=True,
        discount_expires_at__gt=timezone.now(),
        discount_value__gt=0,
    ).first()
    if not referral or Order.objects.filter(user_id=cart.user_id).exists():
        return Decimal("0.00")
    base = sum((line["net_before_coupon"] for line in lines), Decimal(0))
    value = (
        referral.discount_value
        if referral.discount_type == "fixed"
        else base * referral.discount_value / 100
    )
    total = min(base, value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    allocated = Decimal(0)
    eligible = [line for line in lines if line["net_before_coupon"] > 0]
    for index, line in enumerate(eligible):
        share = (
            total - allocated
            if index == len(eligible) - 1
            else min(
                total - allocated,
                line["net_before_coupon"],
                (total * line["net_before_coupon"] / base).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
            )
        )
        allocated += share
        line["promotion_discount"] += share
        line["net_before_coupon"] -= share
        line["applied_promotions"].append(
            {
                "id": str(referral.id),
                "name": "Referral welcome discount",
                "amount": share,
                "referral": True,
            }
        )
    return total


def reward_referral(order):
    config = business_settings()
    if (
        order.status != "delivered"
        or not config.referral_enabled
        or config.referral_reward <= 0
    ):
        return
    with transaction.atomic():
        referral = (
            Referral.objects.select_for_update()
            .filter(customer_id=order.user_id, rewarded_at__isnull=True)
            .first()
        )
        if not referral:
            return
        wallet_change(
            user=referral.referrer,
            currency=get_store_currency(),
            amount=config.referral_reward,
            kind="referral",
            reference=f"referral-{referral.id}",
            reason="Referral customer's first delivered order",
            order=order,
        )
        referral.rewarded_at = timezone.now()
        referral.save(update_fields=("rewarded_at", "updated_at"))
