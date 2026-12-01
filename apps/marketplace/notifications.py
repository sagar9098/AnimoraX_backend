from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.engagement.models import Notification, NotificationTemplate
from apps.engagement.services import EngagementConflict, dispatch_template

from .models import Broadcast, BroadcastDelivery, RestockSubscription
from .policies import business_settings


def notify_restock(variant_id):
    from django.db.models import F

    from apps.inventory.models import Inventory

    if not RestockSubscription.objects.filter(
        variant_id=variant_id, notified_at__isnull=True
    ).exists():
        return 0
    if not business_settings().restock_alerts_enabled:
        return 0
    if not Inventory.objects.filter(
        variant_id=variant_id,
        warehouse__is_active=True,
        on_hand_quantity__gt=F("reserved_quantity"),
    ).exists():
        return 0
    if not RestockSubscription.objects.filter(
        variant_id=variant_id, notified_at__isnull=True
    ).exists():
        return 0
    NotificationTemplate.objects.get_or_create(
        code="product-restocked",
        channel="in_app",
        defaults={
            "subject_template": "A product is back in stock",
            "body_template": (
                "{{ product_name }} is available again. Open /shop/{{ "
                "product_id }} to view it."
            ),
        },
    )
    count = 0
    for pk in RestockSubscription.objects.filter(
        variant_id=variant_id, notified_at__isnull=True
    ).values_list("pk", flat=True)[:200]:
        with transaction.atomic():
            subscription = (
                RestockSubscription.objects.select_for_update()
                .select_related("customer", "variant__product")
                .get(pk=pk)
            )
            if subscription.notified_at:
                continue
            try:
                dispatch_template(
                    user=subscription.customer,
                    template_code="product-restocked",
                    context={
                        "product_name": subscription.variant.product.name,
                        "product_id": str(subscription.variant.product_id),
                    },
                )
            except EngagementConflict:
                continue
            subscription.notified_at = timezone.now()
            subscription.save(update_fields=("notified_at", "updated_at"))
            count += 1
    return count


def process_broadcasts(limit=200):
    queued = 0
    for pk in Broadcast.objects.filter(
        is_active=True, completed_at__isnull=True, scheduled_at__lte=timezone.now()
    ).values_list("pk", flat=True):
        with transaction.atomic():
            broadcast = Broadcast.objects.select_for_update().get(pk=pk)
            if not broadcast.is_active or broadcast.completed_at:
                continue
            recipients = list(
                User.objects.filter(
                    is_active=True,
                    groups__name="customer"
                    if broadcast.audience == "customers"
                    else "seller",
                )
                .exclude(
                    id__in=BroadcastDelivery.objects.filter(broadcast=broadcast).values(
                        "user_id"
                    )
                )
                .distinct()
                .order_by("id")[:limit]
            )
            broadcast.started_at = broadcast.started_at or timezone.now()
            if not recipients:
                broadcast.completed_at = timezone.now()
            broadcast.save(update_fields=("started_at", "completed_at", "updated_at"))
            template, _ = NotificationTemplate.objects.get_or_create(
                code=f"broadcast-{broadcast.id.hex}",
                channel=broadcast.channel,
                defaults={
                    "subject_template": broadcast.subject,
                    "body_template": broadcast.body,
                },
            )
            for user in recipients:
                notification = Notification.objects.create(
                    user=user,
                    template=template,
                    channel=broadcast.channel,
                    subject=broadcast.subject,
                    body=broadcast.body,
                    context={"broadcast_id": str(broadcast.id)},
                )
                BroadcastDelivery.objects.create(
                    broadcast=broadcast, user=user, notification=notification
                )
                queued += 1
    return queued
