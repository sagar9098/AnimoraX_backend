import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from .tax_identifiers import default_tax_identifier_definitions


def default_customer_tax_identifier_types():
    return ["gstin", "vat"]


class Record(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ("-created_at",)


class BusinessSettings(models.Model):
    customer_tax_identifier_definitions = models.JSONField(
        default=default_tax_identifier_definitions, blank=True
    )
    customer_tax_identifier_types = models.JSONField(
        default=default_customer_tax_identifier_types,
        blank=True,
        help_text="Enabled customer tax identifier types: gstin and/or vat.",
    )
    order_editing_enabled = models.BooleanField(default=True)
    seller_order_editing_enabled = models.BooleanField(default=True)
    order_edit_address_enabled = models.BooleanField(default=True)
    order_edit_prices_enabled = models.BooleanField(default=True)
    order_edit_status_enabled = models.BooleanField(default=True)
    order_edit_cod_enabled = models.BooleanField(default=False)
    order_edit_offline_enabled = models.BooleanField(default=False)
    extra_payment_recovery_enabled = models.BooleanField(default=True)
    order_recovery_interval_seconds = models.PositiveIntegerField(
        default=60, validators=[MinValueValidator(30), MaxValueValidator(3600)]
    )
    order_recovery_last_run_at = models.DateTimeField(
        null=True, blank=True, editable=False
    )
    extra_payment_timeout_minutes = models.PositiveIntegerField(
        default=30, validators=[MinValueValidator(5), MaxValueValidator(10080)]
    )
    pending_order_timeout_minutes = models.PositiveIntegerField(
        default=30, validators=[MinValueValidator(5), MaxValueValidator(10080)]
    )

    reports_enabled = models.BooleanField(default=True)
    report_exports_enabled = models.BooleanField(default=True)
    report_row_limit = models.PositiveIntegerField(
        default=5000, validators=[MinValueValidator(100), MaxValueValidator(50000)]
    )
    bulk_catalogue_enabled = models.BooleanField(default=True)
    tax_calculation_mode = models.CharField(
        max_length=12,
        choices=(
            ("category", "Category taxes"),
            ("product", "Product taxes"),
            ("order", "Order-wide taxes"),
        ),
        default="category",
    )
    order_tax_category = models.ForeignKey(
        "catalogue.TaxCategory",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order_tax_policies",
    )
    clearance_enabled = models.BooleanField(default=False)
    delivery_staff_enabled = models.BooleanField(default=False)
    delivery_fee_per_order = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    delivery_minimum_withdrawal = models.DecimalField(
        max_digits=10, decimal_places=2, default=100, validators=[MinValueValidator(0)]
    )
    business_model = models.CharField(
        max_length=12,
        choices=(("single", "Single seller"), ("multi", "Marketplace")),
        default="multi",
    )
    inhouse_seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    seller_registration_enabled = models.BooleanField(default=True)
    seller_product_approval_required = models.BooleanField(default=True)
    maintenance_enabled = models.BooleanField(default=False)
    maintenance_message = models.CharField(
        max_length=500, default="We are updating the store. Please check back shortly."
    )
    cod_enabled = models.BooleanField(default=True)
    guest_checkout_enabled = models.BooleanField(default=True)
    customer_account_deletion_enabled = models.BooleanField(default=True)
    online_payment_enabled = models.BooleanField(default=True)
    offline_payment_enabled = models.BooleanField(default=False)
    wallet_enabled = models.BooleanField(default=False)
    loyalty_enabled = models.BooleanField(default=False)
    pos_enabled = models.BooleanField(default=False)
    pos_holds_enabled = models.BooleanField(default=True)
    pos_non_cash_enabled = models.BooleanField(default=False)
    digital_products_enabled = models.BooleanField(default=False)
    compare_enabled = models.BooleanField(default=True)
    store_follow_enabled = models.BooleanField(default=True)
    seller_storefront_enabled = models.BooleanField(default=True)
    restock_alerts_enabled = models.BooleanField(default=True)
    blog_enabled = models.BooleanField(default=True)
    chat_enabled = models.BooleanField(default=True)
    wholesale_enabled = models.BooleanField(default=False)
    referral_enabled = models.BooleanField(default=False)
    delivery_verification_required = models.BooleanField(default=True)
    minimum_order_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    loyalty_points_per_currency = models.DecimalField(
        max_digits=8, decimal_places=2, default=1, validators=[MinValueValidator(0)]
    )
    loyalty_points_per_credit = models.PositiveIntegerField(
        default=100, validators=[MinValueValidator(1)]
    )
    loyalty_minimum_redeem = models.PositiveIntegerField(
        default=100, validators=[MinValueValidator(1)]
    )
    wallet_topup_bonus_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    referral_reward = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    referral_customer_discount_type = models.CharField(
        max_length=12,
        choices=(("fixed", "Fixed"), ("percentage", "Percentage")),
        default="fixed",
    )
    referral_customer_discount_value = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    referral_customer_discount_days = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(1), MaxValueValidator(365)]
    )
    minimum_withdrawal = models.DecimalField(
        max_digits=12, decimal_places=2, default=100, validators=[MinValueValidator(0)]
    )
    company_name = models.CharField(max_length=180, blank=True)
    company_email = models.EmailField(blank=True)
    company_phone = models.CharField(max_length=30, blank=True)
    company_address = models.TextField(blank=True)
    social_links = models.JSONField(default=dict, blank=True)
    footer_tax_notice_enabled = models.BooleanField(default=True)
    footer_tax_notice = models.CharField(max_length=300, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class Wallet(Record):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    currency = models.CharField(max_length=3)
    balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    points = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "currency"), name="market_wallet_user_currency"
            ),
            models.CheckConstraint(
                condition=Q(balance__gte=0) & Q(points__gte=0),
                name="market_wallet_nonnegative",
            ),
        ]


class WalletEntry(Record):
    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, related_name="entries")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    points_delta = models.BigIntegerField(default=0)
    balance_after = models.DecimalField(max_digits=14, decimal_places=2)
    points_after = models.BigIntegerField()
    kind = models.CharField(max_length=24)
    reference = models.CharField(max_length=160, unique=True)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT
    )
    order = models.ForeignKey(
        "orders.Order", null=True, blank=True, on_delete=models.PROTECT
    )

    def save(self, *args, **kwargs):
        if type(self).objects.filter(pk=self.pk).exists():
            raise TypeError("Wallet history is immutable.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Wallet history is immutable.")


class ContentPage(Record):
    noindex = models.BooleanField(default=False)
    nofollow = models.BooleanField(default=False)
    blog_category = models.ForeignKey(
        "marketplace.BlogCategory", on_delete=models.PROTECT, null=True, blank=True
    )
    writer_name = models.CharField(max_length=150, blank=True)
    click_count = models.PositiveIntegerField(default=0)
    draft_data = models.JSONField(default=dict, blank=True)
    draft_updated_at = models.DateTimeField(null=True, blank=True)
    kind = models.CharField(
        max_length=12,
        choices=(("page", "Page"), ("blog", "Blog post"), ("faq", "FAQ")),
        default="page",
    )
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)
    body = models.TextField()
    excerpt = models.CharField(max_length=500, blank=True)
    image_url = models.URLField(blank=True)
    seo_title = models.CharField(max_length=200, blank=True)
    seo_description = models.CharField(max_length=320, blank=True)
    category = models.CharField(max_length=100, blank=True)
    published = models.BooleanField(default=False)
    publish_at = models.DateTimeField(null=True, blank=True)
    position = models.PositiveIntegerField(default=0)


class StoreSettings(Record):
    storefront = models.JSONField(default=dict, blank=True)
    seller = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    logo_url = models.URLField(blank=True)
    banner_url = models.URLField(blank=True)
    announcement = models.CharField(max_length=500, blank=True)
    vacation_enabled = models.BooleanField(default=False)
    vacation_start = models.DateTimeField(null=True, blank=True)
    vacation_end = models.DateTimeField(null=True, blank=True)
    minimum_order_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    temporary_closed = models.BooleanField(default=False)
    seo_title = models.CharField(max_length=200, blank=True)
    seo_description = models.CharField(max_length=320, blank=True)


class StoreFollow(Record):
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="followed_stores",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="store_followers",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("customer", "seller"), name="market_follow_unique"
            )
        ]


class CompareItem(Record):
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    product = models.ForeignKey("products.Product", on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("customer", "product"), name="market_compare_unique"
            )
        ]


class RestockSubscription(Record):
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    variant = models.ForeignKey("products.ProductVariant", on_delete=models.CASCADE)
    notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("customer", "variant"), name="market_restock_unique"
            )
        ]


class Conversation(Record):
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="store_conversations",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="customer_conversations",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("customer", "seller"), name="market_conversation_unique"
            )
        ]


class Message(Record):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.PROTECT, related_name="messages"
    )
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    body = models.TextField(max_length=5000)
    read_at = models.DateTimeField(null=True, blank=True)


class WithdrawalMethod(Record):
    field_schema = models.JSONField(default=list, blank=True)
    name = models.CharField(max_length=120)
    instructions = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)


class WithdrawalRequest(Record):
    payment_details = models.JSONField(default=dict, blank=True)
    method_snapshot = models.JSONField(default=list, blank=True)
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    method = models.ForeignKey(WithdrawalMethod, on_delete=models.PROTECT)
    currency = models.CharField(max_length=3)
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    account_details = models.TextField(max_length=2000)
    status = models.CharField(
        max_length=12,
        choices=(
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("paid", "Paid"),
            ("rejected", "Rejected"),
        ),
        default="pending",
    )
    admin_note = models.CharField(max_length=500, blank=True)
    payment_reference = models.CharField(max_length=180, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)
    settlement = models.OneToOneField(
        "finance.Settlement", null=True, blank=True, on_delete=models.PROTECT
    )


class WholesalePrice(Record):
    variant = models.ForeignKey(
        "products.ProductVariant",
        on_delete=models.CASCADE,
        related_name="wholesale_prices",
    )
    minimum_quantity = models.DecimalField(
        max_digits=12, decimal_places=3, validators=[MinValueValidator(1)]
    )
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(0)]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("variant", "minimum_quantity"), name="market_wholesale_unique"
            )
        ]


class OfflinePaymentMethod(Record):
    field_schema = models.JSONField(default=list, blank=True)
    name = models.CharField(max_length=100)
    instructions = models.TextField()
    is_active = models.BooleanField(default=True)


class OfflinePaymentSubmission(Record):
    payment_details = models.JSONField(default=dict, blank=True)
    method_snapshot = models.JSONField(default=list, blank=True)
    order = models.OneToOneField("orders.Order", on_delete=models.PROTECT)
    method = models.ForeignKey(OfflinePaymentMethod, on_delete=models.PROTECT)
    transaction_reference = models.CharField(max_length=180)
    note = models.CharField(max_length=500, blank=True)
    status = models.CharField(
        max_length=12,
        choices=(
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ),
        default="pending",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )

    admin_note = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("method", "transaction_reference"),
                name="market_offline_reference_unique",
            )
        ]


class DigitalAsset(Record):
    variant = models.OneToOneField("products.ProductVariant", on_delete=models.PROTECT)
    asset = models.OneToOneField("common.MediaAsset", on_delete=models.PROTECT)
    title = models.CharField(max_length=200)
    download_limit = models.PositiveIntegerField(
        default=5, validators=[MinValueValidator(1)]
    )
    access_days = models.PositiveIntegerField(
        default=365, validators=[MinValueValidator(1)]
    )
    is_active = models.BooleanField(default=True)


class DigitalDownload(Record):
    order_item = models.ForeignKey("orders.OrderItem", on_delete=models.PROTECT)
    digital_asset = models.ForeignKey(DigitalAsset, on_delete=models.PROTECT)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)


class WalletTopUp(Record):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    provider = models.ForeignKey("payments.PaymentProvider", on_delete=models.PROTECT)
    amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    currency = models.CharField(max_length=3)
    bonus = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(
        max_length=12,
        choices=(
            ("creating", "Creating"),
            ("created", "Created"),
            ("paid", "Paid"),
            ("failed", "Failed"),
        ),
        default="creating",
    )
    provider_order_id = models.CharField(max_length=128, blank=True)
    provider_payment_id = models.CharField(max_length=128, blank=True)
    checkout_url = models.URLField(max_length=2048, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)


class Referral(Record):
    discount_type = models.CharField(
        max_length=12,
        default="fixed",
        choices=(("fixed", "Fixed"), ("percentage", "Percentage")),
    )
    discount_value = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    discount_expires_at = models.DateTimeField(null=True, blank=True)
    discount_order = models.OneToOneField(
        "orders.Order",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="referral_discount",
    )
    referrer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="referrals"
    )
    customer = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="referral_source",
    )
    rewarded_at = models.DateTimeField(null=True, blank=True)


class PosSale(Record):
    payment_method = models.CharField(
        max_length=12,
        default="cash",
        choices=(("cash", "Cash"), ("card", "Card receipt"), ("bank", "Bank receipt")),
    )
    payment_reference = models.CharField(max_length=128, blank=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)
    order = models.OneToOneField("orders.Order", on_delete=models.PROTECT)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    warehouse = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT)
    cash_received = models.DecimalField(max_digits=14, decimal_places=2)
    change_due = models.DecimalField(max_digits=14, decimal_places=2)
    idempotency_key = models.CharField(max_length=128, unique=True)


class PosHeldCart(Record):
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="held_pos_carts",
    )
    warehouse = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="pos_held_purchases",
    )
    label = models.CharField(max_length=100, blank=True)
    items = models.JSONField()
    status = models.CharField(
        max_length=12,
        default="held",
        choices=(
            ("held", "Held"),
            ("completed", "Completed"),
            ("discarded", "Discarded"),
        ),
    )
    idempotency_key = models.CharField(max_length=80, unique=True)
    sale = models.OneToOneField(
        PosSale, null=True, blank=True, on_delete=models.PROTECT
    )


class CustomerSegment(Record):
    name = models.CharField(max_length=120)
    filters = models.JSONField(default=dict)
    is_active = models.BooleanField(default=True)


class CurrencyConversionSettings(models.Model):
    enabled = models.BooleanField(default=True)
    mode = models.CharField(
        max_length=12,
        default="manual",
        choices=[
            ("manual", "Manual / JSON"),
            ("free", "Free API"),
            ("paid", "Paid provider"),
        ],
    )
    provider_url = models.URLField(blank=True, max_length=500)
    token_env_var = models.CharField(max_length=128, blank=True)
    encrypted_token = models.BinaryField(default=bytes, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True)
    rate_date = models.CharField(max_length=32, blank=True)


class Broadcast(Record):
    queue_completed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=1000, blank=True)
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="notification_campaigns",
    )
    approved = models.BooleanField(default=True)
    seller_filters = models.JSONField(default=dict, blank=True)
    segments = models.ManyToManyField(CustomerSegment, blank=True)
    recipient_ids = models.JSONField(default=list, blank=True)
    preference_category = models.CharField(max_length=24, default="recommendations")
    subject = models.CharField(max_length=200)
    body = models.TextField(max_length=5000)
    audience = models.CharField(
        max_length=12,
        choices=(
            ("customers", "Customers"),
            ("sellers", "Sellers"),
            ("newsletter", "Newsletter subscribers"),
        ),
        default="customers",
    )
    channel = models.CharField(
        max_length=12,
        choices=(
            ("in_app", "In app"),
            ("email", "Email"),
            ("sms", "SMS"),
            ("push", "Push"),
            ("whatsapp", "WhatsApp"),
        ),
        default="in_app",
    )
    scheduled_at = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)


class BroadcastDelivery(Record):
    broadcast = models.ForeignKey(Broadcast, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    notification = models.OneToOneField(
        "engagement.Notification", on_delete=models.PROTECT
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("broadcast", "user"), name="market_broadcast_user_unique"
            )
        ]


class IntegrationSettings(models.Model):
    ai_sections_enabled = models.BooleanField(default=False)
    ai_section_daily_limit = models.PositiveIntegerField(
        default=50, validators=[MinValueValidator(1), MaxValueValidator(10000)]
    )
    ai_blog_enabled = models.BooleanField(default=False)
    ai_vision_enabled = models.BooleanField(default=False)
    ai_blog_daily_limit = models.PositiveIntegerField(
        default=50, validators=[MinValueValidator(1), MaxValueValidator(10000)]
    )
    ai_vision_daily_limit = models.PositiveIntegerField(
        default=20, validators=[MinValueValidator(1), MaxValueValidator(1000)]
    )
    ai_images_enabled = models.BooleanField(default=False)
    ai_image_model = models.CharField(max_length=120, default="gpt-image-1.5")
    ai_seller_daily_limit = models.PositiveIntegerField(
        default=100, validators=[MinValueValidator(1), MaxValueValidator(10000)]
    )
    ai_customer_daily_limit = models.PositiveIntegerField(
        default=50, validators=[MinValueValidator(1), MaxValueValidator(10000)]
    )
    ai_image_daily_limit = models.PositiveIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(1000)]
    )
    ai_history_enabled = models.BooleanField(default=True)
    facebook_login_enabled = models.BooleanField(default=False)
    facebook_client_id_env_var = models.CharField(
        max_length=128, default="FACEBOOK_CLIENT_ID"
    )
    facebook_client_secret_env_var = models.CharField(
        max_length=128, default="FACEBOOK_CLIENT_SECRET"
    )
    facebook_redirect_uri = models.URLField(blank=True)
    apple_login_enabled = models.BooleanField(default=False)
    apple_client_id_env_var = models.CharField(
        max_length=128, default="APPLE_CLIENT_ID"
    )
    apple_team_id_env_var = models.CharField(max_length=128, default="APPLE_TEAM_ID")
    apple_key_id_env_var = models.CharField(max_length=128, default="APPLE_KEY_ID")
    apple_private_key_env_var = models.CharField(
        max_length=128, default="APPLE_PRIVATE_KEY"
    )
    apple_redirect_uri = models.URLField(blank=True)
    recaptcha_enabled = models.BooleanField(default=False)
    recaptcha_site_key = models.CharField(max_length=200, blank=True)
    recaptcha_secret_env_var = models.CharField(
        max_length=128, default="RECAPTCHA_SECRET_KEY"
    )
    recaptcha_hostname = models.CharField(max_length=255, blank=True)
    recaptcha_min_score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal("0.5"),
        validators=[MinValueValidator(0), MaxValueValidator(1)],
    )
    push_enabled = models.BooleanField(default=False)
    firebase_project_id = models.CharField(max_length=100, blank=True)
    firebase_api_key = models.CharField(max_length=200, blank=True)
    firebase_app_id = models.CharField(max_length=200, blank=True)
    firebase_sender_id = models.CharField(max_length=100, blank=True)
    firebase_vapid_key = models.CharField(max_length=200, blank=True)
    firebase_service_account_env_var = models.CharField(
        max_length=128, default="FIREBASE_SERVICE_ACCOUNT_JSON"
    )
    ai_customer_enabled = models.BooleanField(default=False)
    ai_seller_enabled = models.BooleanField(default=False)
    ai_model = models.CharField(max_length=120, blank=True)
    ai_key_env_var = models.CharField(max_length=128, default="COMMERCE_AI_KEY")
    ai_requests_per_minute = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(30)]
    )
    google_login_enabled = models.BooleanField(default=False)
    google_client_id_env_var = models.CharField(
        max_length=128, default="GOOGLE_CLIENT_ID"
    )
    google_client_secret_env_var = models.CharField(
        max_length=128, default="GOOGLE_CLIENT_SECRET"
    )
    google_redirect_uri = models.URLField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class OAuthState(Record):
    provider = models.CharField(max_length=16, default="google")
    state_digest = models.CharField(max_length=64, unique=True)
    verifier = models.CharField(max_length=128)
    nonce = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)


class SocialIdentity(Record):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    provider = models.CharField(max_length=24)
    subject = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("provider", "subject"), name="market_social_identity_unique"
            )
        ]


class DeliveryAssignment(Record):
    shipment = models.OneToOneField(
        "shipping.Shipment",
        on_delete=models.PROTECT,
        related_name="delivery_assignment",
    )
    staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="delivery_assignments",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assigned_deliveries",
    )
    currency = models.CharField(max_length=3)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2)
    completed_at = models.DateTimeField(null=True, blank=True)
    cash_due = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    cash_collected_at = models.DateTimeField(null=True, blank=True)


class DeliveryAssignmentEvent(Record):
    assignment = models.ForeignKey(
        DeliveryAssignment, on_delete=models.PROTECT, related_name="history"
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="delivery_assignment_events",
    )
    action = models.CharField(max_length=32)
    note = models.CharField(max_length=500, blank=True)


class DeliveryCashRemittance(Record):
    staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="delivery_remittances",
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    currency = models.CharField(max_length=3)
    reference = models.CharField(max_length=160, unique=True)
    note = models.CharField(max_length=500)


class DeliveryWithdrawal(Record):
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    currency = models.CharField(max_length=3)
    account_details = models.TextField(max_length=2000)
    status = models.CharField(
        max_length=12,
        choices=(
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("paid", "Paid"),
            ("rejected", "Rejected"),
        ),
        default="pending",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_delivery_withdrawals",
    )
    note = models.CharField(max_length=500, blank=True)
    payment_reference = models.CharField(max_length=160, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)


class CatalogueImport(Record):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    idempotency_key = models.CharField(max_length=128, unique=True)
    fingerprint = models.CharField(max_length=64)
    row_count = models.PositiveIntegerField()
    result = models.JSONField(default=dict)


class PageSEO(Record):
    path = models.CharField(max_length=255, unique=True)
    title = models.CharField(max_length=160, blank=True)
    description = models.CharField(max_length=320, blank=True)
    canonical_url = models.URLField(blank=True)
    image_url = models.URLField(blank=True)
    index = models.BooleanField(default=True)
    follow = models.BooleanField(default=True)
    noarchive = models.BooleanField(default=False)
    nosnippet = models.BooleanField(default=False)
    noimageindex = models.BooleanField(default=False)
    max_snippet = models.IntegerField(default=-1, validators=[MinValueValidator(-1)])
    max_video_preview = models.IntegerField(
        default=-1, validators=[MinValueValidator(-1)]
    )
    max_image_preview = models.CharField(
        max_length=8,
        choices=(("none", "None"), ("standard", "Standard"), ("large", "Large")),
        default="large",
    )


class CommerceExpense(Record):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    category = models.CharField(max_length=80)
    description = models.CharField(max_length=500)
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    currency = models.CharField(max_length=3)
    incurred_on = models.DateField()
    reference = models.CharField(max_length=160)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("owner", "reference"), name="market_expense_owner_ref"
            )
        ]


class PushDevice(Record):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    token = models.CharField(max_length=4096)
    token_digest = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)


class PushReceipt(Record):
    notification = models.ForeignKey(
        "engagement.Notification", on_delete=models.CASCADE
    )
    device = models.ForeignKey(PushDevice, on_delete=models.CASCADE)
    status = models.CharField(max_length=16, default="pending")
    provider_reference = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("notification", "device"), name="market_push_receipt_unique"
            )
        ]


# Import split model modules only after Record and the core models are defined.
from .ai_models import AIConversation, AIImageJob, AIMessage, AIUsage  # noqa: E402,F401
from .commerce_policy_models import CurrencyRate, FundingBonusCampaign  # noqa: E402,F401
from .customer_models import (  # noqa: E402,F401
    CustomerSearchActivity,
    GuestCheckoutSession,
    GuestDigitalVerification,
    NewsletterDelivery,
    NewsletterSubscriber,
    PayoutProfile,
    ReviewReply,
)
from .digital_models import (  # noqa: E402,F401
    DigitalCreator,
    DigitalOrderFile,
    DigitalProductMetadata,
    PublishingHouse,
)
from .editorial_models import (  # noqa: E402,F401
    BlogCategory,
    ContentRevision,
    ContentTranslation,
    ProductTranslation,
)
from .erp_models import ERPConnection, ERPWebhookDelivery  # noqa: E402,F401
from .operations_models import (  # noqa: E402,F401
    AnalyticsIntegration,
    CategoryShippingRate,
    DeliveryEstimateChange,
    DeliveryLocation,
    DeliveryProfile,
    EmergencyContact,
    ErrorRoute,
    OrderEditCollection,
    OrderExtraCharge,
    OrderReduction,
    OrderRefundPart,
    OrderRevision,
    PaidOrderRevision,
)
from .tax_models import NamedTax  # noqa: E402,F401
