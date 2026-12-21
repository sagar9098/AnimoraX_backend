from django.db.models import Count
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.engagement.models import Notification


def delivery_counts(campaign):
    return dict(
        Notification.objects.filter(context__broadcast_id=str(campaign.pk))
        .order_by()
        .values_list("status")
        .annotate(total=Count("id"))
    )


def reconcile_campaigns():
    from .models import Broadcast

    for campaign in Broadcast.objects.filter(
        queue_completed_at__isnull=False, completed_at__isnull=True
    ).exclude(audience="newsletter"):
        states = delivery_counts(campaign)
        if not any(states.get(s, 0) for s in ("pending", "processing", "failed")):
            Broadcast.objects.filter(pk=campaign.pk, completed_at__isnull=True).update(
                completed_at=timezone.now()
            )


def validate_channel_content(channel, subject, body):
    if channel == "sms" and len(body) > 1600:
        raise ValidationError("SMS messages must not exceed 1600 characters.")
    if channel == "whatsapp":
        # Campaigns may map either field to a template parameter.
        if len(body) > 1024 or len(subject) > 1024:
            raise ValidationError(
                "WhatsApp template parameters must not exceed 1024 characters."
            )


def retry_campaign(campaign):
    if not campaign.approved or not campaign.is_active:
        raise ValidationError("Resume the approved campaign before retrying delivery.")
    from django.conf import settings

    eligible = (
        Notification.objects.filter(
            context__broadcast_id=str(campaign.pk), status="failed"
        )
        .annotate(total_attempts=Count("attempts"))
        .filter(total_attempts__lt=settings.NOTIFICATION_MAX_ATTEMPTS)
    )
    # Materialize a bounded batch: MySQL forbids UPDATE with this aggregate
    # subquery against the same table (error 1093).
    ids = list(eligible.order_by("created_at").values_list("pk", flat=True)[:1000])
    return Notification.objects.filter(pk__in=ids, status="failed").update(
        status="pending", next_attempt_at=None, safe_error_code=""
    )
