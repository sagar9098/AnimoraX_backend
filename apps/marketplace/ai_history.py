from contextlib import contextmanager

from django.conf import settings
from django.core.signing import salted_hmac
from django.db import transaction
from django.utils import timezone
from rest_framework import mixins
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.common import api_serializers as serializers

from .api import AdminResource, EnvelopeMixin
from .models import AIConversation, AIMessage, AIUsage, IntegrationSettings


def ai_identity(request):
    identity = (
        str(request.user.pk)
        if request.user.is_authenticated
        else request.META.get("REMOTE_ADDR", "unknown")
    )
    return salted_hmac("ai-usage", identity, secret=settings.SECRET_KEY).hexdigest()


def shopping_context(request, conversation_id):
    if not conversation_id:
        return []
    if not request.user.is_authenticated:
        raise ValidationError("Sign in to resume a saved conversation.")
    config, _ = IntegrationSettings.objects.get_or_create(pk=1)
    if not config.ai_history_enabled:
        raise ValidationError("Conversation history is disabled.")
    conversation = AIConversation.objects.filter(
        pk=conversation_id, user=request.user
    ).first()
    if not conversation:
        raise ValidationError("Choose a conversation owned by this account.")
    messages = list(
        conversation.messages.order_by("-sequence", "-created_at", "-pk")[:10]
    )
    return [
        {"role": row.role, "content": row.content[:2000]} for row in reversed(messages)
    ]


@contextmanager
def account_ai_usage(request, section):
    now = timezone.now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    with transaction.atomic():
        config, _ = IntegrationSettings.objects.get_or_create(pk=1)
        config = IntegrationSettings.objects.select_for_update().get(pk=config.pk)
        limit = (
            config.ai_section_daily_limit
            if section.startswith("product_ai_")
            else config.ai_vision_daily_limit
            if section in {"product_vision", "blog_vision"}
            else config.ai_blog_daily_limit
            if section.startswith("blog_")
            else config.ai_seller_daily_limit
            if section == "product_copy"
            else config.ai_image_daily_limit
            if section == "product_image"
            else config.ai_customer_daily_limit
        )
        identity = ai_identity(request)
        if (
            AIUsage.objects.filter(
                identity_hash=identity, section=section, created_at__gte=start
            )
            .exclude(status="failed")
            .count()
            >= limit
        ):
            raise ValidationError(
                "Your daily AI generation allowance has been reached."
            )
        usage = AIUsage.objects.create(
            user=request.user if request.user.is_authenticated else None,
            identity_hash=identity,
            section=section,
            model=config.ai_model,
        )
    try:
        yield usage
    except Exception:
        AIUsage.objects.filter(pk=usage.pk).update(
            status="failed", safe_error="generation_failed"
        )
        raise
    else:
        AIUsage.objects.filter(pk=usage.pk).update(status="completed")


def save_shopping_conversation(
    request, prompt, answer, product_ids, conversation_id=None
):
    config, _ = IntegrationSettings.objects.get_or_create(pk=1)
    if not config.ai_history_enabled:
        return None
    with transaction.atomic():
        if conversation_id:
            conversation = (
                AIConversation.objects.select_for_update()
                .filter(pk=conversation_id)
                .first()
            )
            if not conversation or (
                conversation.user_id != request.user.pk
                if request.user.is_authenticated
                else conversation.user_id is not None
                or conversation.guest_hash != ai_identity(request)
            ):
                raise ValidationError("Choose a conversation owned by this account.")
        else:
            conversation = AIConversation.objects.create(
                user=request.user if request.user.is_authenticated else None,
                guest_hash=""
                if request.user.is_authenticated
                else ai_identity(request),
                title=prompt[:150],
                locale=request.headers.get("Accept-Language", "en")[:20],
            )
        AIMessage.objects.create(conversation=conversation, role="user", content=prompt)
        AIMessage.objects.create(
            conversation=conversation,
            role="assistant",
            content=answer[:10000],
            product_ids=product_ids,
        )
        return conversation


class AIConversationSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIConversation
        exclude = ("guest_hash",)
        read_only_fields = ("user", "title", "locale", "created_at", "updated_at")


class AIConversationViewSet(
    EnvelopeMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    GenericViewSet,
):
    permission_classes = (IsAuthenticated,)
    serializer_class = AIConversationSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return AIConversation.objects.none()
        return AIConversation.objects.filter(user=self.request.user)

    def retrieve(self, request, *args, **kwargs):
        conversation = self.get_object()
        return Response(
            {
                **self.get_serializer(conversation).data,
                "messages": list(
                    conversation.messages.values(
                        "id", "role", "content", "product_ids", "created_at"
                    )[:100]
                ),
            }
        )


class AIUsageSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIUsage
        exclude = ("identity_hash",)


class AIUsageAdminViewSet(AdminResource):
    queryset = AIUsage.objects.select_related("user")
    serializer_class = AIUsageSerializer
    http_method_names = ("get", "head", "options")
    search_fields = ("section", "status", "user__email")
