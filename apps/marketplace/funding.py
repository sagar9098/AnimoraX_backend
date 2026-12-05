from copy import copy
from types import SimpleNamespace
from urllib.parse import urlparse, urlunparse

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.common.db_locks import row_lock_options
from apps.payments.providers.base import PaymentProviderError
from apps.payments.providers.registry import registry
from apps.storefront.currency import get_store_currency

from .commerce_policies import funding_bonus
from .models import WalletTopUp
from .policies import require_feature
from .wallets import wallet_change

HOSTED_ADAPTERS = {
    "bkash",
    "sslcommerz",
    "liqpay",
    "paytabs",
    "paymob",
    "paytm",
    "senangpay",
    "stripe",
    "paypal",
    "phonepe",
    "paystack",
    "flutterwave",
    "mercadopago",
}


def payment_context(topup):
    return SimpleNamespace(
        id=topup.id,
        order_id=topup.id,
        amount=topup.amount,
        currency=topup.currency,
        attempt_count=1,
        provider_order_id=topup.provider_order_id,
        provider_payment_id=topup.provider_payment_id,
        order=SimpleNamespace(order_number=f"Wallet {topup.id}", user=topup.user),
    )


def start_topup(*, user, provider, amount, country, idempotency_key):
    require_feature("wallet_enabled")
    require_feature("online_payment_enabled")
    if provider.adapter_code not in HOSTED_ADAPTERS or not provider.is_active:
        raise ValidationError("Choose an available hosted payment gateway.")
    currency = get_store_currency()
    countries = provider.configuration.get("supported_countries", [])
    currencies = provider.configuration.get("supported_currencies", [])
    if (countries and country not in countries) or (
        currencies and currency not in currencies
    ):
        raise ValidationError("This gateway does not support this country or currency.")
    with transaction.atomic():
        from apps.accounts.models import User

        locked_user = User.objects.select_for_update().get(pk=user.pk)
        if not locked_user.is_active or locked_user.deleted_at:
            raise ValidationError("This customer account is no longer active.")
        topup, created = WalletTopUp.objects.get_or_create(
            idempotency_key=idempotency_key,
            defaults={
                "user": user,
                "provider": provider,
                "amount": amount,
                "currency": currency,
                "bonus": funding_bonus(amount, currency),
            },
        )
        if (
            topup.user_id != user.id
            or topup.amount != amount
            or topup.provider_id != provider.id
            or topup.currency != currency
        ):
            raise ValidationError(
                "This payment key was already used for another request."
            )
        if not created:
            return topup
    runtime = copy(provider)
    runtime.configuration = dict(provider.configuration)
    parsed = urlparse(provider.configuration.get("return_url", ""))
    if not parsed.hostname:
        WalletTopUp.objects.filter(pk=topup.id).update(status="failed")
        raise ValidationError("Configure the gateway return URL first.")
    runtime.configuration["return_url"] = urlunparse(
        parsed._replace(
            path="/account/wallet", params="", query="topup={payment_id}", fragment=""
        )
    )
    runtime.configuration["cancel_url"] = runtime.configuration["return_url"]
    try:
        result = registry.get(provider.adapter_code).create_order(
            runtime, payment_context(topup)
        )
        if (
            result.amount != topup.amount
            or result.currency.upper() != topup.currency
            or not result.provider_order_id
            or not result.checkout_url
        ):
            raise PaymentProviderError("invalid_provider_response")
        topup.provider_order_id = result.provider_order_id
        topup.checkout_url = result.checkout_url
        topup.status = "created"
        topup.save()
    except PaymentProviderError as error:
        WalletTopUp.objects.filter(pk=topup.id).update(status="failed")
        raise ValidationError(
            "The payment gateway could not start this top-up."
        ) from error
    return topup


@transaction.atomic
def capture_topup(*, topup_id, amount, currency, provider_payment_id):
    topup = (
        WalletTopUp.objects.select_for_update(**row_lock_options())
        .select_related("user")
        .get(pk=topup_id)
    )
    if (
        topup.amount != amount
        or topup.currency != currency.upper()
        or not provider_payment_id
    ):
        raise ValidationError(
            "Gateway payment amount, currency or reference does not match."
        )
    if topup.status == "paid":
        if topup.provider_payment_id != provider_payment_id:
            raise ValidationError(
                "This top-up was already paid using another transaction."
            )
        return topup
    if topup.status != "created":
        raise ValidationError("This top-up cannot be captured in its current state.")
    wallet_change(
        user=topup.user,
        currency=topup.currency,
        amount=topup.amount + topup.bonus,
        kind="topup",
        reference=f"topup-{topup.id}",
        reason="Verified wallet funding including configured bonus",
    )
    topup.status = "paid"
    topup.provider_payment_id = provider_payment_id
    topup.save(update_fields=("status", "provider_payment_id", "updated_at"))
    return topup


def verify_topup(topup):
    if topup.status == "paid":
        return topup
    try:
        result = registry.get(topup.provider.adapter_code).verify_payment(
            topup.provider, payment_context(topup), topup.provider_order_id, ""
        )
    except PaymentProviderError as error:
        raise ValidationError("The gateway has not confirmed this top-up.") from error
    if (
        result.status != "captured"
        or result.provider_order_id != topup.provider_order_id
    ):
        raise ValidationError("This top-up has not been captured.")
    return capture_topup(
        topup_id=topup.id,
        amount=result.amount,
        currency=result.currency,
        provider_payment_id=result.provider_payment_id,
    )
