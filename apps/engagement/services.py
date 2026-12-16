import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.template import Context, Template
from django.utils import timezone

from apps.accounts.models import User
from apps.common.db_locks import row_lock_options
from apps.common.media import claim_media_assets
from apps.common.models import MediaAsset
from apps.orders.models import Order, OrderItem, OrderStatus, SellerOrder

from .delivery import process_notification
from .models import (
    ModerationStatus,
    Notification,
    NotificationTemplate,
    ProductReview,
    ReviewMedia,
    SellerReview,
    SupportMessage,
    SupportTicket,
    SupportTicketHistory,
)


class EngagementError(Exception):
    pass


class EngagementConflict(EngagementError):
    pass


def create_product_review(*, customer, order_item, rating, title, body, media):
    with transaction.atomic():
        try:
            item = (
                OrderItem.objects.select_for_update(**row_lock_options())
                .select_related("seller_order__order", "product")
                .get(pk=order_item)
            )
        except OrderItem.DoesNotExist as error:
            raise EngagementConflict("The order item does not exist.") from error
        if item.seller_order.order.user_id != customer.id:
            raise EngagementConflict("The order item belongs to another customer.")
        if item.seller_order.status != OrderStatus.DELIVERED:
            raise EngagementConflict("Only delivered items can be reviewed.")
        if not item.product_id:
            raise EngagementConflict("The original product is unavailable.")
        try:
            review = ProductReview.objects.create(
                customer=customer,
                product=item.product,
                order_item=item,
                rating=rating,
                title=title,
                body=body,
            )
        except IntegrityError as error:
            raise EngagementConflict("This order item was already reviewed.") from error
        try:
            assets = claim_media_assets(
                owner=customer,
                asset_ids=media,
                purpose=MediaAsset.Purpose.REVIEW_MEDIA,
                claim_type="review_media",
                claim_id=review.id,
            )
        except DjangoValidationError as error:
            raise EngagementConflict("; ".join(error.messages)) from error
        ReviewMedia.objects.bulk_create(
            [ReviewMedia(product_review=review, asset=asset) for asset in assets]
        )
        return review


def create_seller_review(*, customer, seller_order, rating, body):
    with transaction.atomic():
        try:
            suborder = SellerOrder.objects.select_for_update().get(
                pk=seller_order, order__user=customer
            )
        except SellerOrder.DoesNotExist as error:
            raise EngagementConflict("The seller order does not exist.") from error
        if suborder.status != OrderStatus.DELIVERED:
            raise EngagementConflict("Only delivered seller orders can be reviewed.")
        try:
            return SellerReview.objects.create(
                customer=customer,
                seller=suborder.seller,
                seller_order=suborder,
                rating=rating,
                body=body,
            )
        except IntegrityError as error:
            raise EngagementConflict(
                "This seller order was already reviewed."
            ) from error


def moderate_review(*, review, approve, actor, note=""):
    with transaction.atomic():
        locked = type(review).objects.select_for_update().get(pk=review.pk)
        if locked.status != ModerationStatus.PENDING:
            raise EngagementConflict("Only pending reviews can be moderated.")
        if not approve and not note.strip():
            raise EngagementConflict("A rejection note is required.")
        locked.status = (
            ModerationStatus.APPROVED if approve else ModerationStatus.REJECTED
        )
        locked.moderation_note = note
        locked.moderated_by = actor
        locked.moderated_at = timezone.now()
        locked.save(
            update_fields=(
                "status",
                "moderation_note",
                "moderated_by",
                "moderated_at",
                "updated_at",
            )
        )
        return locked


def _render(source, context):
    return Template(source).render(Context(context, autoescape=True))


def dispatch_template(*, user, template_code, context):
    from .preferences import choices_for, notification_allowed

    choices = choices_for(user.pk)
    templates = list(
        NotificationTemplate.objects.filter(
            code=template_code, is_active=True
        ).order_by("channel")
    )
    if not templates:
        raise EngagementConflict("No active notification template exists.")
    notifications = []
    with transaction.atomic():
        for template in templates:
            if not notification_allowed(user.pk, template, choices):
                continue
            from .email_presentation import template_presentation

            notification = Notification.objects.create(
                user=user,
                template=template,
                channel=template.channel,
                context={
                    **context,
                    "email_presentation": template_presentation(template),
                },
                subject=_render(template.subject_template, context),
                body=_render(template.body_template, context),
            )
            notifications.append(notification)
    for index, notification in enumerate(notifications):
        if notification.channel == NotificationTemplate.Channel.IN_APP:
            notifications[index] = process_notification(notification.id)
    return notifications


def mark_notification_read(*, notification):
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=("read_at",))
    return notification


def create_ticket(*, customer, subject, order, message, attachment):
    with transaction.atomic():
        linked_order = None
        if order:
            try:
                linked_order = Order.objects.get(pk=order, user=customer)
            except Order.DoesNotExist as error:
                raise EngagementConflict(
                    "The order belongs to another customer."
                ) from error
        ticket = SupportTicket.objects.create(
            customer=customer, subject=subject, order=linked_order
        )
        message_id = uuid.uuid4()
        asset = None
        if attachment:
            try:
                asset = claim_media_assets(
                    owner=customer,
                    asset_ids=[attachment],
                    purpose=MediaAsset.Purpose.SUPPORT_ATTACHMENT,
                    claim_type="support_message",
                    claim_id=message_id,
                )[0]
            except DjangoValidationError as error:
                raise EngagementConflict("; ".join(error.messages)) from error
        SupportMessage.objects.create(
            id=message_id,
            ticket=ticket,
            author=customer,
            body=message,
            attachment_asset=asset,
        )
        SupportTicketHistory.objects.create(
            ticket=ticket,
            status=ticket.status,
            actor=customer,
            note="Support ticket opened.",
        )
        return ticket


def add_ticket_message(
    *, ticket, actor, body, attachment, is_internal=False, customer=False
):
    if customer:
        if ticket.customer_id != actor.id:
            raise EngagementConflict("The ticket belongs to another customer.")
        if ticket.status == SupportTicket.Status.CLOSED:
            raise EngagementConflict("A closed ticket cannot receive messages.")
        is_internal = False
    with transaction.atomic():
        message_id = uuid.uuid4()
        asset = None
        if attachment:
            try:
                asset = claim_media_assets(
                    owner=actor,
                    asset_ids=[attachment],
                    purpose=MediaAsset.Purpose.SUPPORT_ATTACHMENT,
                    claim_type="support_message",
                    claim_id=message_id,
                )[0]
            except DjangoValidationError as error:
                raise EngagementConflict("; ".join(error.messages)) from error
        message = SupportMessage.objects.create(
            id=message_id,
            ticket=ticket,
            author=actor,
            body=body,
            attachment_asset=asset,
            is_internal=is_internal,
        )
        ticket.updated_at = timezone.now()
        ticket.save(update_fields=("updated_at",))
    return message


def update_ticket(
    *, ticket, actor, status=None, priority=None, assigned_to=None, note=""
):
    with transaction.atomic():
        locked = SupportTicket.objects.select_for_update().get(pk=ticket.pk)
        changed_status = status and status != locked.status
        if priority:
            locked.priority = priority
        if "assigned_to" in locals() and assigned_to is not None:
            try:
                locked.assigned_to = User.objects.get(pk=assigned_to)
            except User.DoesNotExist as error:
                raise EngagementConflict("The assignee does not exist.") from error
        if status:
            locked.status = status
            locked.resolved_at = (
                timezone.now()
                if status
                in {SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED}
                else None
            )
        locked.save()
        if changed_status:
            SupportTicketHistory.objects.create(
                ticket=locked, status=locked.status, actor=actor, note=note
            )
        return locked
