from django.contrib import admin

from .models import (
    Payment,
    PaymentProvider,
    PaymentTransaction,
    PaymentWebhookEvent,
    Refund,
)


@admin.register(PaymentProvider)
class PaymentProviderAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "code",
        "adapter_code",
        "is_active",
        "is_default",
        "updated_at",
    )
    list_filter = ("adapter_code", "is_active", "is_default")
    search_fields = ("name", "code")


class PaymentTransactionInline(admin.TabularInline):
    model = PaymentTransaction
    extra = 0
    can_delete = False
    readonly_fields = (
        "transaction_type",
        "status",
        "idempotency_key",
        "provider_reference",
        "amount",
        "currency",
        "error_code",
        "snapshot",
        "created_at",
    )

    def has_add_permission(self, request, obj=None):
        return False


class RefundInline(admin.TabularInline):
    model = Refund
    extra = 0
    can_delete = False
    readonly_fields = (
        "idempotency_key",
        "amount",
        "currency",
        "reason",
        "status",
        "provider_refund_id",
        "failure_code",
        "created_at",
        "processed_at",
    )

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        "order",
        "provider",
        "status",
        "amount",
        "refunded_amount",
        "currency",
        "created_at",
    )
    list_filter = ("status", "provider", "currency")
    search_fields = (
        "order__order_number",
        "provider_order_id",
        "provider_payment_id",
    )
    readonly_fields = (
        "order",
        "provider",
        "idempotency_key",
        "status",
        "amount",
        "refunded_amount",
        "currency",
        "provider_order_id",
        "provider_payment_id",
        "attempt_count",
        "failure_code",
        "paid_at",
        "failed_at",
        "created_at",
        "updated_at",
    )
    inlines = (PaymentTransactionInline, RefundInline)


@admin.register(PaymentWebhookEvent)
class PaymentWebhookEventAdmin(admin.ModelAdmin):
    list_display = (
        "provider",
        "event_type",
        "event_id",
        "status",
        "signature_verified",
        "created_at",
    )
    list_filter = ("provider", "event_type", "status", "signature_verified")
    search_fields = (
        "event_id",
        "provider_payment_id",
        "provider_refund_id",
    )
    readonly_fields = (
        "provider",
        "event_id",
        "event_type",
        "payload_digest",
        "signature_verified",
        "status",
        "provider_payment_id",
        "provider_refund_id",
        "error_code",
        "processed_at",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
