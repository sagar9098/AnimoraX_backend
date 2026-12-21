import json
import os
import smtplib
import uuid
from dataclasses import dataclass
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.common.outbound import urlopen

from .models import Notification, NotificationAttempt, NotificationTemplate


class NotificationDeliveryError(Exception):
    def __init__(self, safe_code):
        self.safe_code = safe_code
        super().__init__(safe_code)


@dataclass(frozen=True)
class NotificationDeliveryResult:
    provider_reference: str


def post_json(url, payload, headers, timeout):
    parsed = urlparse(url)
    local_development = settings.DEBUG and parsed.hostname in {
        "localhost",
        "127.0.0.1",
    }
    if parsed.scheme != "https" and not local_development:
        raise NotificationDeliveryError("invalid_endpoint")
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310
            body = response.read().decode("utf-8")
    except HTTPError as error:
        raise NotificationDeliveryError(f"http_{error.code}") from error
    except (TimeoutError, URLError) as error:
        raise NotificationDeliveryError("network_error") from error
    try:
        return json.loads(body) if body else {}
    except json.JSONDecodeError as error:
        raise NotificationDeliveryError("invalid_response") from error


def _http_delivery(notification, *, channel, transport):
    endpoint = getattr(settings, f"NOTIFICATION_{channel.upper()}_ENDPOINT", "")
    if not endpoint:
        raise NotificationDeliveryError("provider_not_configured")
    token_env = getattr(settings, f"NOTIFICATION_{channel.upper()}_TOKEN_ENV_VAR", "")
    token = os.getenv(token_env, "") if token_env else ""
    if token_env and not token:
        raise NotificationDeliveryError("missing_credentials")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    recipient = (
        notification.user.mobile_number
        if channel
        in (NotificationTemplate.Channel.SMS, NotificationTemplate.Channel.WHATSAPP)
        else str(notification.user_id)
    )
    if not recipient:
        raise NotificationDeliveryError("recipient_unavailable")
    result = transport(
        endpoint,
        {
            "recipient": recipient,
            "subject": notification.subject,
            "body": notification.body,
            "context": notification.context,
        },
        headers,
        settings.NOTIFICATION_DELIVERY_TIMEOUT_SECONDS,
    )
    reference = result.get("message_id") if isinstance(result, dict) else None
    if (
        not isinstance(reference, str)
        or not reference.strip()
        or len(reference) > 128
        or result.get("error")
        or result.get("success") is False
    ):
        raise NotificationDeliveryError("provider_rejected")
    return NotificationDeliveryResult(provider_reference=reference)


def deliver_notification(notification, *, transport=post_json, email_sender=send_mail):
    if notification.channel == NotificationTemplate.Channel.SMS:
        from .sms import deliver_sms

        result = deliver_sms(notification, transport=transport)
        if result is not None:
            return result
    if notification.channel == NotificationTemplate.Channel.WHATSAPP:
        from .models import WhatsAppSettings

        provider = settings.WHATSAPP_PROVIDER
        if provider == "meta" or WhatsAppSettings.objects.filter(pk=1).exists():
            from .whatsapp import deliver_whatsapp

            return deliver_whatsapp(notification, transport=transport)
        if provider != "bridge":
            raise NotificationDeliveryError("invalid_provider_config")
    if notification.channel == NotificationTemplate.Channel.PUSH:
        from apps.marketplace.ai import integration_settings

        if integration_settings().push_enabled:
            from apps.marketplace.push import deliver_push

            return deliver_push(notification)
        raise NotificationDeliveryError("push_disabled_by_admin")
    if notification.channel == NotificationTemplate.Channel.IN_APP:
        return NotificationDeliveryResult(
            provider_reference=f"in-app-{uuid.uuid4().hex}"
        )
    if notification.channel == NotificationTemplate.Channel.EMAIL:
        from .email_presentation import notification_html

        html = notification_html(notification)
        if not notification.user.email:
            raise NotificationDeliveryError("recipient_unavailable")
        sent = email_sender(
            notification.subject,
            notification.body,
            settings.DEFAULT_FROM_EMAIL,
            [notification.user.email],
            fail_silently=False,
            **({"html_message": html} if html else {}),
        )
        if sent != 1:
            raise NotificationDeliveryError("provider_rejected")
        return NotificationDeliveryResult(
            provider_reference=f"email-{uuid.uuid4().hex}"
        )
    if notification.channel in {
        NotificationTemplate.Channel.SMS,
        NotificationTemplate.Channel.WHATSAPP,
        NotificationTemplate.Channel.PUSH,
    }:
        return _http_delivery(
            notification,
            channel=notification.channel,
            transport=transport,
        )
    raise NotificationDeliveryError("unsupported_channel")


def process_notification(
    notification_id, *, transport=post_json, email_sender=send_mail
):
    now = timezone.now()
    stale_before = now - timedelta(
        seconds=settings.NOTIFICATION_PROCESSING_LEASE_SECONDS
    )
    claimed = (
        Notification.objects.filter(pk=notification_id)
        .filter(
            Q(status__in=(Notification.Status.PENDING, Notification.Status.FAILED))
            | Q(
                status=Notification.Status.PROCESSING,
                processing_started_at__lt=stale_before,
            )
        )
        .update(
            status=Notification.Status.PROCESSING,
            safe_error_code="",
            provider_reference="",
            processing_started_at=now,
        )
    )
    if not claimed:
        return Notification.objects.get(pk=notification_id)
    notification = Notification.objects.select_related("user", "template").get(
        pk=notification_id
    )
    from .preferences import notification_allowed

    campaign_paused = False
    if notification.context.get("broadcast_id"):
        from apps.marketplace.models import Broadcast

        campaign_paused = (
            not Broadcast.objects.filter(
                pk=notification.context["broadcast_id"], is_active=True, approved=True
            )
            .filter(
                Q(seller__isnull=True)
                | Q(seller__is_active=True, seller__deleted_at__isnull=True)
            )
            .exists()
        )
    if campaign_paused:
        Notification.objects.filter(pk=notification_id).update(
            status=Notification.Status.PENDING,
            safe_error_code="campaign_paused",
            processing_started_at=None,
        )
        return Notification.objects.get(pk=notification_id)
    if not notification.user.is_active or not notification_allowed(
        notification.user_id, notification.template
    ):
        Notification.objects.filter(pk=notification_id).update(
            status=Notification.Status.SKIPPED,
            safe_error_code="preference_disabled",
            processing_started_at=None,
        )
        return Notification.objects.get(pk=notification_id)
    try:
        result = deliver_notification(
            notification,
            transport=transport,
            email_sender=email_sender,
        )
    except (OSError, smtplib.SMTPException):
        error = NotificationDeliveryError("network_error")
        with transaction.atomic():
            Notification.objects.filter(pk=notification_id).update(
                status=Notification.Status.FAILED,
                safe_error_code=error.safe_code,
                processing_started_at=None,
            )
            NotificationAttempt.objects.create(
                notification_id=notification_id,
                status=Notification.Status.FAILED,
                safe_error_code=error.safe_code,
            )
    except NotificationDeliveryError as error:
        with transaction.atomic():
            Notification.objects.filter(pk=notification_id).update(
                status=Notification.Status.FAILED,
                safe_error_code=error.safe_code,
                processing_started_at=None,
            )
            NotificationAttempt.objects.create(
                notification_id=notification_id,
                status=Notification.Status.FAILED,
                safe_error_code=error.safe_code,
            )
    else:
        with transaction.atomic():
            sent_at = timezone.now()
            Notification.objects.filter(pk=notification_id).update(
                status=Notification.Status.SENT,
                provider_reference=result.provider_reference,
                safe_error_code="",
                sent_at=sent_at,
                processing_started_at=None,
            )
            NotificationAttempt.objects.create(
                notification_id=notification_id,
                status=Notification.Status.SENT,
                provider_reference=result.provider_reference,
            )
    current = Notification.objects.get(pk=notification_id)
    if current.status == Notification.Status.FAILED:
        attempts = current.attempts.count()
        Notification.objects.filter(pk=current.pk).update(
            next_attempt_at=timezone.now()
            + timedelta(seconds=min(3600, 60 * 2 ** min(attempts, 6)))
        )
    return Notification.objects.get(pk=notification_id)


def process_pending_notifications(
    *, limit=100, retry_failed=False, retry_transient=False
):
    statuses = [Notification.Status.PENDING]
    if retry_failed:
        statuses.append(Notification.Status.FAILED)
    stale_before = timezone.now() - timedelta(
        seconds=settings.NOTIFICATION_PROCESSING_LEASE_SECONDS
    )
    eligible = Q(status__in=statuses) | Q(
        status=Notification.Status.PROCESSING,
        processing_started_at__lt=stale_before,
    )
    if retry_transient:
        eligible |= Q(
            status=Notification.Status.FAILED,
            safe_error_code__in=(
                "network_error",
                "http_429",
                "http_500",
                "http_502",
                "http_503",
                "http_504",
                "push_provider_unavailable",
                "push_delivery_incomplete",
            ),
        ) & (Q(next_attempt_at__lte=timezone.now()) | Q(next_attempt_at__isnull=True))
    from apps.marketplace.models import Broadcast

    inactive = list(
        Broadcast.objects.filter(
            Q(is_active=False)
            | Q(approved=False)
            | Q(seller__is_active=False)
            | Q(seller__deleted_at__isnull=False)
        ).values_list("id", flat=True)
    )
    ids = list(
        Notification.objects.filter(eligible)
        .exclude(
            pk__in=Notification.objects.filter(
                context__broadcast_id__in=[str(pk) for pk in inactive]
            ).values("pk")
        )
        .annotate(attempt_count=Count("attempts"))
        .filter(
            Q(status__in=(Notification.Status.PENDING, Notification.Status.PROCESSING))
            | Q(attempt_count__lt=settings.NOTIFICATION_MAX_ATTEMPTS)
        )
        .order_by("created_at")
        .values_list("id", flat=True)[:limit]
    )
    return [process_notification(notification_id) for notification_id in ids]
