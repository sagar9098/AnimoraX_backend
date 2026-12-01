"""Customer communication records with explicit ownership and consent."""

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from .models import Record


class NewsletterSubscriber(Record):
    email = models.EmailField(unique=True)
    status = models.CharField(
        max_length=16,
        choices=(
            ("pending", "Pending confirmation"),
            ("subscribed", "Subscribed"),
            ("unsubscribed", "Unsubscribed"),
        ),
        default="pending",
    )
    consent_text = models.CharField(max_length=500)
    consent_at = models.DateTimeField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)
    token_version = models.PositiveIntegerField(default=1)
    last_confirmation_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("email"), name="newsletter_email_ci_unique")
        ]

    def __str__(self):
        return self.email


class ReviewReply(Record):
    review = models.ForeignKey(
        "engagement.ProductReview", on_delete=models.PROTECT, related_name="replies"
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    body = models.TextField(max_length=5000)
    is_public = models.BooleanField(default=True)

    class Meta:
        ordering = ("created_at",)

    def __str__(self):
        return f"Reply to {self.review_id}"


class GuestCheckoutSession(Record):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    cart = models.OneToOneField("carts.Cart", on_delete=models.PROTECT)
    token_hash = models.CharField(max_length=64, unique=True)
    email = models.EmailField()
    expires_at = models.DateTimeField()

    def __str__(self):
        return f"Guest checkout {self.pk}"


class PayoutProfile(Record):
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    method = models.ForeignKey("marketplace.WithdrawalMethod", on_delete=models.PROTECT)
    name = models.CharField(max_length=100)
    payment_details = models.JSONField(default=dict)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("seller", "name"), name="payout_profile_seller_name_unique"
            )
        ]

    def __str__(self):
        return self.name


class CustomerSearchActivity(Record):
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    query = models.CharField(max_length=160)
    search_count = models.PositiveIntegerField(default=1)
    last_searched_at = models.DateTimeField()

    class Meta:
        ordering = ("-last_searched_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("customer", "query"), name="customer_search_query_unique"
            )
        ]

    def __str__(self):
        return self.query


class GuestDigitalVerification(Record):
    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.PROTECT)
    session = models.ForeignKey(GuestCheckoutSession, on_delete=models.PROTECT)
    code_hash = models.CharField(max_length=128)
    sent_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    blocked_until = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("order_item", "session"),
                name="guest_digital_item_session_unique",
            )
        ]

    def __str__(self):
        return str(self.order_item_id)


class NewsletterDelivery(Record):
    broadcast = models.ForeignKey("marketplace.Broadcast", on_delete=models.PROTECT)
    subscriber = models.ForeignKey(NewsletterSubscriber, on_delete=models.PROTECT)
    status = models.CharField(
        max_length=16,
        choices=(("sending", "Sending"), ("sent", "Sent"), ("failed", "Needs review")),
        default="sending",
    )
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("broadcast", "subscriber"),
                name="newsletter_campaign_recipient_unique",
            )
        ]
