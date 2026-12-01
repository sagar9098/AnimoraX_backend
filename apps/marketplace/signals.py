from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.inventory.models import Inventory
from apps.orders.models import Order

from .referrals import reward_referral
from .wallets import reward_delivered_order


@receiver(post_save, sender=Order)
def order_rewards(sender, instance, **kwargs):
    reward_delivered_order(instance)
    reward_referral(instance)
    from django.db import transaction

    from .erp import enqueue_order_event
    from .models import ERPConnection

    if ERPConnection.objects.filter(is_active=True).exclude(webhook_url="").exists():
        transaction.on_commit(lambda: enqueue_order_event(instance.pk))


@receiver(post_save, sender=Inventory)
def inventory_restock(sender, instance, **kwargs):
    from .notifications import notify_restock

    notify_restock(instance.variant_id)
