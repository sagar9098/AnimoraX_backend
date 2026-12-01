from django.conf import settings
from django.db import models

from .models import Record


class ERPConnection(Record):
    name = models.CharField(max_length=120)
    key_prefix = models.CharField(max_length=24, unique=True)
    token_hash = models.CharField(max_length=128)
    scopes = models.JSONField(default=list)
    webhook_url = models.URLField(max_length=500, blank=True)
    webhook_secret_env_var = models.CharField(max_length=128, blank=True)
    is_active = models.BooleanField(default=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_dispatched_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    def __str__(self):
        return self.name


class ERPWebhookDelivery(Record):
    connection = models.ForeignKey(ERPConnection, on_delete=models.PROTECT)
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT)
    event_key = models.CharField(max_length=180, unique=True)
    status = models.CharField(
        max_length=12,
        choices=(
            ("pending", "Pending"),
            ("processing", "Processing"),
            ("sent", "Sent"),
            ("failed", "Failed"),
        ),
        default="pending",
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    processing_started_at = models.DateTimeField(null=True, blank=True)
    response_code = models.PositiveSmallIntegerField(null=True, blank=True)
    safe_error = models.CharField(max_length=64, blank=True)
    payload = models.JSONField(default=dict)

    def __str__(self):
        return self.event_key
