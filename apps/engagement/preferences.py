"""Customer notification choices, enforced both when queued and before delivery."""

from django.db import transaction
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import NotificationPreference

CHANNELS = ("push", "in_app", "sms", "email", "whatsapp")
CATEGORIES = (
    "orders",
    "price_drop",
    "back_in_stock",
    "recommendations",
    "reviews",
    "support",
    "general",
)


def default_channels():
    # Preserve existing transactional delivery; promotional communication needs opt-in.
    return {
        channel: {category: category != "recommendations" for category in CATEGORIES}
        for channel in CHANNELS
    }


def choices_for(user_id):
    row = NotificationPreference.objects.filter(user_id=user_id).first()
    result = default_channels()
    if row and isinstance(row.channels, dict):
        for channel in CHANNELS:
            values = row.channels.get(channel, {})
            if isinstance(values, dict):
                result[channel].update(
                    {
                        key: value
                        for key, value in values.items()
                        if key in CATEGORIES and isinstance(value, bool)
                    }
                )
    return result


def template_category(template):
    code = template.code.lower().replace("_", "-")
    # Authentication/security messages cannot be disabled by marketing preferences.
    if code.startswith(("otp-", "password-", "security-", "account-verification")):
        return None
    explicit = getattr(template, "preference_category", "auto")
    if explicit in CATEGORIES:
        return explicit
    if code.startswith(("order-", "seller-new-order", "payment-", "refund-")):
        return "orders"
    if "restock" in code or "back-in-stock" in code:
        return "back_in_stock"
    if "price-drop" in code:
        return "price_drop"
    if "review" in code or "feedback" in code:
        return "reviews"
    if code.startswith(("support-", "ticket-")):
        return "support"
    if code.startswith(("broadcast-", "recommend", "promotion-", "campaign-")):
        return "recommendations"
    return "general"


def notification_allowed(user_id, template, choices=None):
    category = template_category(template)
    return category is None or (choices or choices_for(user_id)).get(
        template.channel, {}
    ).get(category, False)


class NotificationPreferencesView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response(
            {"status": "success", "data": {"channels": choices_for(request.user.pk)}}
        )

    def patch(self, request):
        if not isinstance(request.data, dict) or set(request.data) != {"channels"}:
            raise ValidationError("Submit channels only.")
        patch = request.data["channels"]
        if not isinstance(patch, dict) or set(patch) - set(CHANNELS):
            raise ValidationError("Invalid notification channels.")
        for values in patch.values():
            if (
                not isinstance(values, dict)
                or set(values) - set(CATEGORIES)
                or any(type(value) is not bool for value in values.values())
            ):
                raise ValidationError("Each category must be a true/false setting.")
        with transaction.atomic():
            # Lock a row that always exists, including concurrent first-time updates.
            type(request.user).objects.select_for_update().get(pk=request.user.pk)
            current = choices_for(request.user.pk)
            for channel, values in patch.items():
                current[channel].update(values)
            NotificationPreference.objects.update_or_create(
                user=request.user, defaults={"channels": current}
            )
        return Response({"status": "success", "data": {"channels": current}})
