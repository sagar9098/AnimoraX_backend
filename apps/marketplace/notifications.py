from django.db import transaction
from django.utils import timezone

from apps.common.db_locks import row_lock_options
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
                RestockSubscription.objects.select_for_update(**row_lock_options())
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
    from .customer_segments import campaign_users

    queued = 0
    for pk in Broadcast.objects.filter(
        is_active=True,
        approved=True,
        queue_completed_at__isnull=True,
        scheduled_at__lte=timezone.now(),
    ).values_list("pk", flat=True):
        if Broadcast.objects.filter(pk=pk, audience="newsletter").exists():
            queued += deliver_newsletter(pk, limit)
            continue
        with transaction.atomic():
            broadcast = Broadcast.objects.select_for_update().get(pk=pk)
            if (
                not broadcast.is_active
                or not broadcast.approved
                or broadcast.queue_completed_at
            ):
                continue
            recipients = list(
                campaign_users(broadcast)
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
                broadcast.queue_completed_at = timezone.now()
            broadcast.save(update_fields=("started_at", "queue_completed_at", "updated_at"))
            template, _ = NotificationTemplate.objects.get_or_create(
                code=f"broadcast-{broadcast.id.hex}",
                channel=broadcast.channel,
                defaults={
                    "preference_category": broadcast.preference_category,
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
                    context={
                        "broadcast_id": str(broadcast.id),
                        "preference_category": broadcast.preference_category,
                    },
                )
                BroadcastDelivery.objects.create(
                    broadcast=broadcast, user=user, notification=notification
                )
                queued += 1
    return queued


def deliver_newsletter(broadcast_id, limit):
    from urllib.parse import urlencode

    from django.conf import settings
    from django.core.mail import send_mail

    from .customer_communications import subscription_token
    from .models import NewsletterDelivery, NewsletterSubscriber

    count = 0
    # Claim individual recipients under the campaign lock. Network delivery runs
    # outside transactions; uncertain failures are recorded, never auto-replayed.
    for _ in range(limit):
        with transaction.atomic():
            campaign = Broadcast.objects.select_for_update().get(pk=broadcast_id)
            if (
                not campaign.is_active
                or campaign.completed_at
                or campaign.channel != "email"
            ):
                break
            subscriber = (
                NewsletterSubscriber.objects.filter(
                    status="subscribed", confirmed_at__isnull=False
                )
                .exclude(
                    pk__in=NewsletterDelivery.objects.filter(broadcast=campaign).values(
                        "subscriber_id"
                    )
                )
                .order_by("pk")
                .first()
            )
            if not subscriber:
                campaign.completed_at = timezone.now()
                campaign.save(update_fields=("completed_at", "updated_at"))
                break
            campaign.started_at = campaign.started_at or timezone.now()
            campaign.save(update_fields=("started_at", "updated_at"))
            delivery = NewsletterDelivery.objects.create(
                broadcast=campaign, subscriber=subscriber
            )
        if not NewsletterSubscriber.objects.filter(
            pk=subscriber.pk, status="subscribed"
        ).exists():
            NewsletterDelivery.objects.filter(pk=delivery.pk).update(status="failed")
            continue
        origin = (settings.PUBLIC_SITE_URL or "http://localhost:3000").rstrip("/")
        link = (
            origin
            + "/newsletter?"
            + urlencode(
                {
                    "action": "unsubscribe",
                    "token": subscription_token(subscriber, "unsubscribe"),
                }
            )
        )
        try:
            sent = send_mail(
                campaign.subject,
                campaign.body + "\n\nUnsubscribe: " + link,
                settings.DEFAULT_FROM_EMAIL,
                [subscriber.email],
            )
        except Exception:
            NewsletterDelivery.objects.filter(pk=delivery.pk).update(status="failed")
        else:
            NewsletterDelivery.objects.filter(pk=delivery.pk).update(
                status="sent" if sent else "failed",
                sent_at=timezone.now() if sent else None,
            )
            count += int(bool(sent))
    return count
