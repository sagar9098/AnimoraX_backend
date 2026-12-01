from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.orders.models import Order
from apps.payments.models import Payment, PaymentProvider
from apps.payments.providers.base import PaymentVerificationResult
from apps.payments.services.processor import PaymentError, _capture_verified

from .models import OfflinePaymentSubmission


@transaction.atomic
def review_offline(*, submission, actor, status, note):
    submission = OfflinePaymentSubmission.objects.select_for_update().get(
        pk=submission.id
    )
    if submission.status == "approved":
        if status != "approved":
            raise ValidationError("An approved payment cannot be rejected.")
        return submission
    order = Order.objects.select_for_update().get(pk=submission.order_id)
    if order.status != "payment_pending" or order.payment_method != "offline":
        raise ValidationError("This order is not awaiting an offline payment.")
    if status == "approved":
        provider, _ = PaymentProvider.objects.get_or_create(
            code="internal-offline",
            defaults={
                "name": "Verified offline payment",
                "adapter_code": "internal_cash",
                "is_active": False,
                "key_secret_env_var": "INTERNAL_OFFLINE_NOT_EXTERNAL",
                "webhook_secret_env_var": "INTERNAL_OFFLINE_NOT_EXTERNAL",
            },
        )
        payment, _ = Payment.objects.get_or_create(
            order=order,
            defaults={
                "provider": provider,
                "status": "created",
                "amount": order.grand_total,
                "currency": order.currency,
                "provider_order_id": str(order.id),
                "idempotency_key": f"offline-{submission.id}",
            },
        )
        result = PaymentVerificationResult(
            str(order.id),
            submission.transaction_reference,
            order.grand_total,
            order.currency,
            "captured",
        )
        try:
            _capture_verified(payment.id, result, f"offline-{submission.id}")
        except PaymentError as error:
            raise ValidationError(str(error)) from error
    submission.status = status
    submission.reviewed_by = actor
    submission.admin_note = note
    submission.save()
    return submission
