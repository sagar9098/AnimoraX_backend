import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class ModerationStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"


MODERATION_STATUS_CHOICES = ModerationStatus.choices


class ProductAnalyticsEvent(models.Model):
    class EventType(models.TextChoices):
        VIEW = "view", "Product view"
        ADD_TO_CART = "add_to_cart", "Add to cart"

    product = models.ForeignKey(
        "products.Product", on_delete=models.CASCADE, related_name="analytics_events"
    )
    event_type = models.CharField(max_length=16, choices=EventType.choices)
    visitor_hash = models.CharField(max_length=64)
    event_date = models.DateField()
    event_count = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("product", "event_type", "visitor_hash", "event_date"),
                name="eng_product_event_visitor_day_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("product", "event_type", "event_date"),
                name="eng_product_event_day_idx",
            ),
            models.Index(fields=("event_date",), name="eng_product_event_date_idx"),
        ]


class ProductReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="product_reviews",
    )
    product = models.ForeignKey(
        "products.Product", on_delete=models.PROTECT, related_name="customer_reviews"
    )
    order_item = models.OneToOneField(
        "orders.OrderItem", on_delete=models.PROTECT, related_name="product_review"
    )
    rating = models.PositiveSmallIntegerField(
        validators=(MinValueValidator(1), MaxValueValidator(5))
    )
    title = models.CharField(max_length=160, blank=True)
    body = models.TextField()
    status = models.CharField(
        max_length=16,
        choices=ModerationStatus.choices,
        default=ModerationStatus.PENDING,
    )
    moderation_note = models.TextField(blank=True)
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="moderated_product_reviews",
        null=True,
        blank=True,
    )
    moderated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("product", "status", "created_at"),
                name="review_product_status_idx",
            )
        ]


class SellerReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="seller_reviews",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="received_seller_reviews",
    )
    seller_order = models.OneToOneField(
        "orders.SellerOrder", on_delete=models.PROTECT, related_name="seller_review"
    )
    rating = models.PositiveSmallIntegerField(
        validators=(MinValueValidator(1), MaxValueValidator(5))
    )
    body = models.TextField(blank=True)
    status = models.CharField(
        max_length=16,
        choices=ModerationStatus.choices,
        default=ModerationStatus.PENDING,
    )
    moderation_note = models.TextField(blank=True)
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="moderated_seller_reviews",
        null=True,
        blank=True,
    )
    moderated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)


class ReviewMedia(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product_review = models.ForeignKey(
        ProductReview, on_delete=models.PROTECT, related_name="media"
    )
    asset = models.OneToOneField(
        "common.MediaAsset",
        on_delete=models.PROTECT,
        related_name="review_media",
        null=True,
        blank=True,
    )
    url = models.URLField(max_length=500, blank=True)
    media_type = models.CharField(max_length=16, default="image")
    created_at = models.DateTimeField(auto_now_add=True)


class SmsSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    provider = models.CharField(max_length=12, default="twilio", choices=[("twilio", "Twilio"), ("bridge", "HTTPS bridge")])
    account_sid = models.CharField(max_length=34, blank=True)
    sender = models.CharField(max_length=40, blank=True)
    messaging_service_sid = models.CharField(max_length=34, blank=True)
    endpoint = models.URLField(max_length=500, blank=True)
    encrypted_token = models.BinaryField(default=bytes, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class WhatsAppSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    phone_number_id = models.CharField(max_length=40, blank=True)
    graph_version = models.CharField(max_length=12, default="v27.0")
    encrypted_token = models.BinaryField(default=bytes, blank=True)
    templates = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)


class NotificationTemplate(models.Model):
    email_show_social = models.BooleanField(default=True)
    email_show_pages = models.BooleanField(default=True)
    email_facebook_url = models.URLField(max_length=500, blank=True)
    email_instagram_url = models.URLField(max_length=500, blank=True)
    email_youtube_url = models.URLField(max_length=500, blank=True)
    email_privacy_url = models.URLField(max_length=500, blank=True)
    email_terms_url = models.URLField(max_length=500, blank=True)
    email_logo_url = models.URLField(max_length=500, blank=True)
    email_banner_url = models.URLField(max_length=500, blank=True)
    email_button_text = models.CharField(max_length=80, blank=True)
    email_button_url = models.URLField(max_length=500, blank=True)
    email_footer = models.CharField(max_length=500, blank=True)
    email_show_branding = models.BooleanField(default=True)

    class Channel(models.TextChoices):
        IN_APP = "in_app", "In app"
        EMAIL = "email", "Email"
        SMS = "sms", "SMS"
        PUSH = "push", "Push"
        WHATSAPP = "whatsapp", "WhatsApp"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.SlugField(max_length=80)
    channel = models.CharField(max_length=16, choices=Channel.choices)
    subject_template = models.CharField(max_length=255, blank=True)
    body_template = models.TextField()
    is_active = models.BooleanField(default=True)
    preference_category = models.CharField(
        max_length=24,
        default="auto",
        choices=[
            ("auto", "Automatic"),
            ("orders", "My orders"),
            ("price_drop", "Price drops"),
            ("back_in_stock", "Back in stock"),
            ("recommendations", "Recommendations"),
            ("reviews", "Feedback and reviews"),
            ("support", "Support updates"),
            ("general", "Other updates"),
        ],
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("code", "channel"), name="notification_template_code_channel"
            )
        ]


class Notification(models.Model):
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="notifications",
    )
    template = models.ForeignKey(
        NotificationTemplate,
        on_delete=models.PROTECT,
        related_name="notifications",
    )
    channel = models.CharField(
        max_length=16, choices=NotificationTemplate.Channel.choices
    )
    context = models.JSONField(default=dict)
    subject = models.CharField(max_length=255, blank=True)
    body = models.TextField()
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    provider_reference = models.CharField(max_length=128, blank=True)
    safe_error_code = models.CharField(max_length=64, blank=True)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("user", "read_at", "created_at"),
                name="notification_user_read_idx",
            )
        ]


NOTIFICATION_STATUS_CHOICES = Notification.Status.choices


class NotificationPreference(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="notification_preference",
    )
    channels = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)


class NotificationAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    notification = models.ForeignKey(
        Notification, on_delete=models.PROTECT, related_name="attempts"
    )
    status = models.CharField(max_length=16, choices=Notification.Status.choices)
    provider_reference = models.CharField(max_length=128, blank=True)
    safe_error_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Notification attempts are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Notification attempts are immutable.")


class SupportTicket(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In progress"
        WAITING_CUSTOMER = "waiting_customer", "Waiting for customer"
        RESOLVED = "resolved", "Resolved"
        CLOSED = "closed", "Closed"

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="support_tickets",
    )
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.PROTECT,
        related_name="support_tickets",
        null=True,
        blank=True,
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="assigned_support_tickets",
        null=True,
        blank=True,
    )
    subject = models.CharField(max_length=180)
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.OPEN
    )
    priority = models.CharField(
        max_length=16, choices=Priority.choices, default=Priority.NORMAL
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-updated_at",)
        indexes = [
            models.Index(
                fields=("status", "priority", "updated_at"),
                name="support_status_priority_idx",
            )
        ]


SUPPORT_TICKET_STATUS_CHOICES = SupportTicket.Status.choices


class SupportMessage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(
        SupportTicket, on_delete=models.PROTECT, related_name="messages"
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="support_messages",
    )
    body = models.TextField()
    attachment_asset = models.OneToOneField(
        "common.MediaAsset",
        on_delete=models.PROTECT,
        related_name="support_message",
        null=True,
        blank=True,
    )
    attachment_url = models.URLField(max_length=500, blank=True)
    is_internal = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.CheckConstraint(
                condition=(
                    ~Q(body="")
                    | ~Q(attachment_url="")
                    | Q(attachment_asset__isnull=False)
                ),
                name="support_message_has_content",
            )
        ]


class SupportTicketHistory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(
        SupportTicket, on_delete=models.PROTECT, related_name="status_history"
    )
    status = models.CharField(max_length=24, choices=SupportTicket.Status.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="support_ticket_events",
        null=True,
        blank=True,
    )
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Support ticket history is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Support ticket history is immutable.")
