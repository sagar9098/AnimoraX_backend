from drf_spectacular.utils import extend_schema_field

from apps.common import api_serializers as serializers

from .models import (
    Notification,
    NotificationAttempt,
    NotificationTemplate,
    ProductReview,
    ReviewMedia,
    SellerReview,
    SupportMessage,
    SupportTicket,
    SupportTicketHistory,
)


class ReviewMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = ReviewMedia
        fields = ("id", "asset", "url", "media_type", "created_at")

    def get_url(self, media):
        if media.asset_id:
            return f"/api/backend/uploads/{media.asset_id}/download/"
        return media.url


class ProductReviewSerializer(serializers.ModelSerializer):
    media = ReviewMediaSerializer(many=True, read_only=True)
    customer_email = serializers.EmailField(source="customer.email", read_only=True)

    class Meta:
        model = ProductReview
        fields = (
            "id",
            "customer",
            "customer_email",
            "product",
            "order_item",
            "rating",
            "title",
            "body",
            "status",
            "moderation_note",
            "media",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("customer", "product", "status", "moderation_note")


class ProductReviewCreateSerializer(serializers.Serializer):
    order_item = serializers.UUIDField()
    rating = serializers.IntegerField(min_value=1, max_value=5)
    title = serializers.CharField(max_length=160, required=False, default="")
    body = serializers.CharField()
    media = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        default=list,
        max_length=8,
    )


class SellerReviewSerializer(serializers.ModelSerializer):
    customer_email = serializers.EmailField(source="customer.email", read_only=True)

    class Meta:
        model = SellerReview
        fields = (
            "id",
            "customer",
            "customer_email",
            "seller",
            "seller_order",
            "rating",
            "body",
            "status",
            "moderation_note",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("customer", "seller", "status", "moderation_note")


def public_reviewer_name(user):
    """Show reviewers as "First L." so public pages never expose contact data."""
    first = (user.first_name or "").strip()
    last = (user.last_name or "").strip()
    if not first:
        return "Verified buyer"
    return f"{first} {last[0]}." if last else first


class PublicProductReviewSerializer(serializers.ModelSerializer):
    media = ReviewMediaSerializer(many=True, read_only=True)
    reviewer_name = serializers.SerializerMethodField()

    class Meta:
        model = ProductReview
        fields = (
            "id",
            "reviewer_name",
            "product",
            "rating",
            "title",
            "body",
            "media",
            "created_at",
        )
        read_only_fields = fields

    def get_reviewer_name(self, review) -> str:
        return public_reviewer_name(review.customer)


class PublicSellerReviewSerializer(serializers.ModelSerializer):
    reviewer_name = serializers.SerializerMethodField()

    class Meta:
        model = SellerReview
        fields = ("id", "reviewer_name", "seller", "rating", "body", "created_at")
        read_only_fields = fields

    def get_reviewer_name(self, review) -> str:
        return public_reviewer_name(review.customer)


class SellerReviewCreateSerializer(serializers.Serializer):
    seller_order = serializers.UUIDField()
    rating = serializers.IntegerField(min_value=1, max_value=5)
    body = serializers.CharField(required=False, default="", allow_blank=True)


class ModerationSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, default="", allow_blank=True)


class NotificationAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationAttempt
        fields = (
            "id",
            "status",
            "provider_reference",
            "safe_error_code",
            "created_at",
        )


class NotificationSerializer(serializers.ModelSerializer):
    category = serializers.SerializerMethodField()

    def get_category(self, notification):
        from .preferences import template_category

        return template_category(notification.template) or "security"

    template_code = serializers.CharField(source="template.code", read_only=True)
    attempts = NotificationAttemptSerializer(many=True, read_only=True)

    class Meta:
        model = Notification
        fields = (
            "id",
            "template_code",
            "category",
            "channel",
            "subject",
            "body",
            "status",
            "provider_reference",
            "safe_error_code",
            "read_at",
            "created_at",
            "sent_at",
            "attempts",
        )


class NotificationTemplateSerializer(serializers.ModelSerializer):
    def validate(self, attrs):
        from urllib.parse import urlsplit

        for field in (
            "email_logo_url",
            "email_banner_url",
            "email_button_url",
            "email_facebook_url",
            "email_instagram_url",
            "email_youtube_url",
            "email_privacy_url",
            "email_terms_url",
        ):
            value = attrs.get(field, "")
            if value and (
                urlsplit(value).scheme != "https" or urlsplit(value).username
            ):
                raise serializers.ValidationError({field: "Use a public HTTPS URL."})
        return attrs

    class Meta:
        model = NotificationTemplate
        fields = "__all__"
        read_only_fields = ("id", "created_at", "updated_at")


class NotificationDispatchSerializer(serializers.Serializer):
    user = serializers.UUIDField()
    template_code = serializers.SlugField(max_length=80)
    context = serializers.JSONField(required=False, default=dict)


class SupportMessageSerializer(serializers.ModelSerializer):
    author_email = serializers.EmailField(source="author.email", read_only=True)
    attachment_url = serializers.SerializerMethodField()

    class Meta:
        model = SupportMessage
        fields = (
            "id",
            "author",
            "author_email",
            "body",
            "attachment_asset",
            "attachment_url",
            "is_internal",
            "created_at",
        )

    def get_attachment_url(self, message):
        if message.attachment_asset_id:
            return f"/api/backend/uploads/{message.attachment_asset_id}/download/"
        return message.attachment_url


class SupportHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = SupportTicketHistory
        fields = ("id", "status", "actor", "note", "created_at")


class SupportTicketSerializer(serializers.ModelSerializer):
    messages = serializers.SerializerMethodField()
    status_history = SupportHistorySerializer(many=True, read_only=True)

    class Meta:
        model = SupportTicket
        fields = (
            "id",
            "customer",
            "order",
            "assigned_to",
            "subject",
            "status",
            "priority",
            "messages",
            "status_history",
            "created_at",
            "updated_at",
            "resolved_at",
        )

    @extend_schema_field(SupportMessageSerializer(many=True))
    def get_messages(self, ticket):
        messages = ticket.messages.select_related("author")
        request = self.context.get("request")
        if request and ticket.customer_id == request.user.id:
            messages = messages.filter(is_internal=False)
        return SupportMessageSerializer(messages, many=True).data


class SupportTicketCreateSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=180)
    order = serializers.UUIDField(required=False, allow_null=True)
    message = serializers.CharField()
    attachment = serializers.UUIDField(required=False, allow_null=True, default=None)


class SupportMessageCreateSerializer(serializers.Serializer):
    body = serializers.CharField(required=False, default="", allow_blank=True)
    attachment = serializers.UUIDField(required=False, allow_null=True, default=None)
    is_internal = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if not attrs["body"] and not attrs["attachment"]:
            raise serializers.ValidationError("A message or attachment is required.")
        return attrs


class SupportTicketUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=SupportTicket.Status.choices, required=False
    )
    priority = serializers.ChoiceField(
        choices=SupportTicket.Priority.choices, required=False
    )
    assigned_to = serializers.UUIDField(required=False, allow_null=True)
    note = serializers.CharField(required=False, default="", allow_blank=True)
