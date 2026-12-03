from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import BusinessSettings, StoreSettings


def business_settings():
    return BusinessSettings.objects.get_or_create(
        pk=1,
        defaults={
            "delivery_verification_required": getattr(
                settings, "DELIVERY_VERIFICATION_REQUIRED", True
            )
        },
    )[0]


def require_feature(name):
    if not getattr(business_settings(), name):
        raise ValidationError(
            "This feature is currently disabled by the administrator."
        )


def validate_purchase_policy(*, method, merchandise_total):
    config = business_settings()
    if method in {"pos_cash", "pos_card", "pos_bank"}:
        if method != "pos_cash" and not config.pos_non_cash_enabled:
            raise ValidationError("Non-cash POS receipts are disabled.")
        require_feature("pos_enabled")
        return
    if config.maintenance_enabled:
        raise ValidationError(config.maintenance_message)
    fields = {
        "cod": "cod_enabled",
        "online": "online_payment_enabled",
        "offline": "offline_payment_enabled",
        "wallet": "wallet_enabled",
    }
    if method not in fields or not getattr(config, fields[method]):
        raise ValidationError("The selected payment method is no longer available.")
    if merchandise_total < config.minimum_order_amount:
        raise ValidationError("This order no longer meets the minimum purchase amount.")


def store_can_sell(seller_id):
    from apps.accounts.models import User

    if not User.objects.filter(pk=seller_id, is_active=True).exists():
        return False
    config = business_settings()
    if config.business_model == "single" and config.inhouse_seller_id != seller_id:
        return False
    store = StoreSettings.objects.filter(seller_id=seller_id).first()
    if not store:
        return True
    if store.temporary_closed:
        return False
    now = timezone.now()
    return not (
        store.vacation_enabled
        and (not store.vacation_start or store.vacation_start <= now)
        and (not store.vacation_end or store.vacation_end >= now)
    )
