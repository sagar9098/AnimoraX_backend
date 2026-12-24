import re
import uuid
from decimal import Decimal
from urllib.parse import urlparse

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.orders.models import Order

ENVIRONMENT_VARIABLE_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,127}$")
SENSITIVE_CONFIGURATION_TERMS = (
    "secret",
    "password",
    "credential",
    "private_key",
    "access_token",
    "api_key",
)


def _contains_sensitive_key(value):
    if isinstance(value, dict):
        return any(
            any(term in str(key).lower() for term in SENSITIVE_CONFIGURATION_TERMS)
            or _contains_sensitive_key(nested)
            for key, nested in value.items()
        )
    if isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


class PaymentProvider(models.Model):
    class Adapter(models.TextChoices):
        MANUAL = "manual", "Manual"
        RAZORPAY = "razorpay", "Razorpay"
        STRIPE = "stripe", "Stripe"
        PAYPAL = "paypal", "PayPal"
        PHONEPE = "phonepe", "PhonePe"
        PAYSTACK = "paystack", "Paystack"
        FLUTTERWAVE = "flutterwave", "Flutterwave"
        MERCADOPAGO = "mercadopago", "Mercado Pago"
        SSLCOMMERZ = "sslcommerz", "SSLCOMMERZ"
        BKASH = "bkash", "bKash"
        PAYTABS = "paytabs", "PayTabs"
        PAYMOB = "paymob", "Paymob"
        PAYTM = "paytm", "Paytm"
        LIQPAY = "liqpay", "LiqPay"
        SENANGPAY = "senangpay", "senangPay"
        WALLET = "wallet", "Customer wallet (internal)"
        INTERNAL_CASH = "internal_cash", "Manual payout (internal)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    code = models.SlugField(max_length=64, unique=True)
    adapter_code = models.CharField(max_length=32, choices=Adapter.choices)
    encrypted_credentials = models.BinaryField(default=bytes, editable=False)
    key_id_env_var = models.CharField(max_length=128, blank=True)
    key_secret_env_var = models.CharField(max_length=128, blank=True)
    webhook_secret_env_var = models.CharField(max_length=128)
    configuration = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-is_default", "name")
        constraints = [
            models.UniqueConstraint(
                fields=("is_default",),
                condition=Q(is_default=True),
                name="payment_one_default_provider",
            )
        ]

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        required_fields = ("key_secret_env_var", "webhook_secret_env_var")
        if self.adapter_code in {
            self.Adapter.RAZORPAY,
            self.Adapter.PAYPAL,
            self.Adapter.PHONEPE,
            self.Adapter.SSLCOMMERZ,
            self.Adapter.PAYTABS,
            self.Adapter.PAYMOB,
            self.Adapter.PAYTM,
            self.Adapter.LIQPAY,
            self.Adapter.SENANGPAY,
        }:
            required_fields += ("key_id_env_var",)
        for field_name in required_fields:
            value = getattr(self, field_name)
            if not ENVIRONMENT_VARIABLE_NAME.fullmatch(value):
                errors[field_name] = (
                    "Use an uppercase environment-variable name; never store a "
                    "credential value."
                )
        if _contains_sensitive_key(self.configuration):
            errors["configuration"] = (
                "Credential-like keys are forbidden; use environment variables."
            )
        base_url = self.configuration.get("base_url")
        if base_url and urlparse(base_url).scheme != "https":
            errors["configuration"] = "Payment provider base_url must use HTTPS."
        for url_name in ("auth_url", "return_url", "cancel_url", "callback_url"):
            value = self.configuration.get(url_name)
            parsed = urlparse(value) if value else None
            if value and not (
                parsed.scheme == "https"
                or (
                    parsed.scheme == "http"
                    and parsed.hostname in {"localhost", "127.0.0.1"}
                )
            ):
                errors["configuration"] = (
                    f"Payment provider {url_name} must use HTTPS "
                    "(localhost HTTP is allowed for development)."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class Payment(models.Model):
    class Status(models.TextChoices):
        INITIALIZING = "initializing", "Initializing"
        CREATED = "created", "Created"
        AUTHORIZED = "authorized", "Authorized"
        CAPTURED = "captured", "Captured"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        PARTIALLY_REFUNDED = "partially_refunded", "Partially refunded"
        REFUNDED = "refunded", "Refunded"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.OneToOneField(
        Order,
        on_delete=models.PROTECT,
        related_name="payment",
    )
    provider = models.ForeignKey(
        PaymentProvider,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.INITIALIZING,
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    refunded_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
    )
    currency = models.CharField(max_length=3)
    provider_order_id = models.CharField(max_length=128, blank=True, db_index=True)
    provider_payment_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
    )
    checkout_url = models.URLField(max_length=2048, blank=True)
    attempt_count = models.PositiveIntegerField(default=1)
    failure_code = models.CharField(max_length=64, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gte=0) & Q(refunded_amount__gte=0),
                name="payment_amounts_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(refunded_amount__lte=models.F("amount")),
                name="payment_refund_within_amount",
            ),
            models.UniqueConstraint(
                fields=("provider", "provider_order_id"),
                condition=~Q(provider_order_id=""),
                name="payment_provider_order_uniq",
            ),
            models.UniqueConstraint(
                fields=("provider", "provider_payment_id"),
                condition=~Q(provider_payment_id=""),
                name="payment_provider_payment_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("order", "status"),
                name="payment_order_status_idx",
            )
        ]

    def __str__(self):
        return f"{self.order.order_number} - {self.status}"


class PaymentTransaction(models.Model):
    class Type(models.TextChoices):
        CREATE = "create", "Create"
        VERIFY = "verify", "Verify"
        WEBHOOK = "webhook", "Webhook"
        FAILURE = "failure", "Failure"
        RETRY = "retry", "Retry"
        CANCEL = "cancel", "Cancel"
        REFUND = "refund", "Refund"

    class Status(models.TextChoices):
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"
        PENDING = "pending", "Pending"
        IGNORED = "ignored", "Ignored"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="transactions",
    )
    transaction_type = models.CharField(max_length=16, choices=Type.choices)
    status = models.CharField(max_length=16, choices=Status.choices)
    idempotency_key = models.CharField(max_length=160, unique=True)
    provider_reference = models.CharField(max_length=128, blank=True)
    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )
    currency = models.CharField(max_length=3, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    snapshot = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=("payment", "created_at"),
                name="payment_tx_payment_time_idx",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Payment transactions are immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Payment transactions are immutable.")

    def __str__(self):
        return f"{self.payment_id} - {self.transaction_type}"


class Refund(models.Model):
    recovery_extra_charge = models.OneToOneField(
        "marketplace.OrderExtraCharge",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="recovery_refund",
    )

    supplemental_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    wallet_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    destination = models.CharField(
        max_length=16,
        choices=(
            ("original", "Original payment method"),
            ("wallet", "Customer wallet"),
            ("split", "Original payment and wallet"),
        ),
        default="original",
    )
    manual_reference = models.CharField(max_length=128, blank=True)

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSED = "processed", "Processed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    reason = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    provider_refund_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
    )
    failure_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(supplemental_amount__gte=0)
                & Q(
                    supplemental_amount__lte=models.F("amount")
                    - models.F("wallet_amount")
                ),
                name="refund_supplement_share_valid",
            ),
            models.CheckConstraint(
                condition=Q(wallet_amount__gte=0)
                & Q(wallet_amount__lte=models.F("amount")),
                name="refund_wallet_share_valid",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=Decimal("0")),
                name="payment_refund_positive",
            ),
            models.UniqueConstraint(
                fields=("provider_refund_id",),
                condition=~Q(provider_refund_id=""),
                name="payment_provider_refund_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.payment_id} - {self.amount}"


class PaymentWebhookEvent(models.Model):
    class Status(models.TextChoices):
        RECEIVED = "received", "Received"
        PROCESSED = "processed", "Processed"
        IGNORED = "ignored", "Ignored"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.ForeignKey(
        PaymentProvider,
        on_delete=models.PROTECT,
        related_name="webhook_events",
    )
    event_id = models.CharField(max_length=128)
    event_type = models.CharField(max_length=80)
    payload_digest = models.CharField(max_length=64)
    signature_verified = models.BooleanField(default=False)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.RECEIVED,
    )
    provider_payment_id = models.CharField(max_length=128, blank=True)
    provider_refund_id = models.CharField(max_length=128, blank=True)
    error_code = models.CharField(max_length=64, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("provider", "event_id"),
                name="payment_webhook_event_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("provider", "status", "created_at"),
                name="payment_webhook_status_idx",
            )
        ]

    def __str__(self):
        return f"{self.provider.code} - {self.event_type}"
