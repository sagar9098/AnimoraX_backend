from django.conf import settings
from django.db import models, transaction
from django.db.models import Max

from .models import Record


class AIConversation(Record):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True
    )
    guest_hash = models.CharField(max_length=64, blank=True)
    title = models.CharField(max_length=150)
    locale = models.CharField(max_length=20, default="en")

    def __str__(self):
        return self.title


class AIMessage(Record):
    sequence = models.PositiveIntegerField(default=0)
    conversation = models.ForeignKey(
        AIConversation, on_delete=models.CASCADE, related_name="messages"
    )
    role = models.CharField(
        max_length=12, choices=(("user", "User"), ("assistant", "Assistant"))
    )
    content = models.TextField(max_length=10000)
    product_ids = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ("sequence", "created_at", "pk")

    def save(self, *args, **kwargs):
        if self._state.adding and not self.sequence:
            with transaction.atomic():
                AIConversation.objects.select_for_update().get(pk=self.conversation_id)
                last = (
                    AIMessage.objects.filter(
                        conversation_id=self.conversation_id
                    ).aggregate(last=Max("sequence"))["last"]
                    or 0
                )
                self.sequence = last + 1
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.conversation_id}: {self.role}"


class AIUsage(Record):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    identity_hash = models.CharField(max_length=64)
    section = models.CharField(max_length=32)
    status = models.CharField(
        max_length=12,
        choices=(
            ("pending", "Pending"),
            ("completed", "Completed"),
            ("failed", "Failed"),
        ),
        default="pending",
    )
    model = models.CharField(max_length=100)
    safe_error = models.CharField(max_length=64, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("identity_hash", "section", "created_at"),
                name="ai_identity_section_time_idx",
            )
        ]

    def __str__(self):
        return f"{self.section}: {self.status}"


class AIImageJob(Record):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    product = models.ForeignKey("products.Product", on_delete=models.PROTECT)
    prompt = models.TextField(max_length=2000)
    model = models.CharField(max_length=120)
    idempotency_key = models.CharField(max_length=100, unique=True)
    usage = models.OneToOneField(AIUsage, on_delete=models.PROTECT)
    status = models.CharField(
        max_length=16,
        choices=(
            ("queued", "Queued"),
            ("processing", "Processing"),
            ("completed", "Completed"),
            ("failed", "Failed"),
        ),
        default="queued",
    )
    asset = models.OneToOneField(
        "common.MediaAsset", on_delete=models.PROTECT, null=True, blank=True
    )
    applied_image = models.OneToOneField(
        "products.ProductImage", on_delete=models.PROTECT, null=True, blank=True
    )
    started_at = models.DateTimeField(null=True, blank=True)
    safe_error = models.CharField(max_length=64, blank=True)

    def __str__(self):
        return f"Image job {self.pk}: {self.status}"
