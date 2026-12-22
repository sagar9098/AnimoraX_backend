from decimal import Decimal
from urllib.parse import urlparse

from django.core.exceptions import ValidationError as DjangoValidationError

from apps.accounts.models import User
from apps.common import api_serializers as serializers
from apps.inventory.models import Warehouse
from apps.payments.models import PaymentProvider
from apps.products.models import Product, ProductVariant
from apps.promotions.models import Coupon, Promotion

from . import models


class BusinessSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.BusinessSettings
        exclude = ("id",)
        read_only_fields = ("updated_at", "order_recovery_last_run_at")

    def validate(self, attrs):
        from .tax_identifiers import (
            TaxIdentifierDefinitionSerializer,
            default_tax_identifier_definitions,
        )

        definitions = attrs.get(
            "customer_tax_identifier_definitions",
            getattr(
                self.instance,
                "customer_tax_identifier_definitions",
                default_tax_identifier_definitions(),
            ),
        )
        checked = TaxIdentifierDefinitionSerializer(data=definitions, many=True)
        checked.is_valid(raise_exception=True)
        definitions = checked.validated_data
        codes = [item["code"] for item in definitions]
        if len(codes) != len(set(codes)) or len(codes) > 50:
            raise serializers.ValidationError(
                {
                    "customer_tax_identifier_definitions": (
                        "Use unique codes and at most 50 types."
                    )
                }
            )
        if "customer_tax_identifier_definitions" in attrs:
            attrs["customer_tax_identifier_definitions"] = definitions
        allowed_identifier_types = set(codes)
        identifier_types = attrs.get(
            "customer_tax_identifier_types",
            getattr(self.instance, "customer_tax_identifier_types", ["gstin", "vat"]),
        )
        if (
            not isinstance(identifier_types, list)
            or any(not isinstance(value, str) for value in identifier_types)
            or len(identifier_types) != len(set(identifier_types))
            or not set(identifier_types).issubset(allowed_identifier_types)
        ):
            raise serializers.ValidationError(
                {
                    "customer_tax_identifier_types": (
                        "Choose enabled identifiers from the tax definitions."
                    )
                }
            )
        tax_mode = attrs.get(
            "tax_calculation_mode",
            getattr(self.instance, "tax_calculation_mode", "category"),
        )
        tax_category = attrs.get(
            "order_tax_category", getattr(self.instance, "order_tax_category", None)
        )
        if tax_mode == "order" and (not tax_category or not tax_category.is_active):
            raise serializers.ValidationError(
                {
                    ("order_tax_category"): (
                        "Choose an active tax category for order-wide taxation."
                    )
                }
            )
        if (
            tax_mode == "product"
            and getattr(self.instance, "tax_calculation_mode", "category") != "product"
        ):
            if (
                Product.objects.filter(status="approved")
                .exclude(taxes__is_active=True)
                .exists()
            ):
                raise serializers.ValidationError(
                    {
                        ("tax_calculation_mode"): (
                            "Assign active taxes to all approved products before "
                            "enabling product-wise taxation."
                        )
                    }
                )
        if (
            attrs.get(
                "referral_customer_discount_type",
                getattr(self.instance, "referral_customer_discount_type", "fixed"),
            )
            == "percentage"
            and attrs.get(
                "referral_customer_discount_value",
                getattr(self.instance, "referral_customer_discount_value", 0),
            )
            > 100
        ):
            raise serializers.ValidationError(
                {"referral_customer_discount_value": "Percentage cannot exceed 100."}
            )
        business_model = attrs.get(
            "business_model", getattr(self.instance, "business_model", "multi")
        )
        seller = attrs.get(
            "inhouse_seller", getattr(self.instance, "inhouse_seller", None)
        )
        if business_model == "single" and not seller:
            raise serializers.ValidationError(
                {"inhouse_seller": "Choose the store owner for single-seller mode."}
            )
        if seller and (
            not seller.is_active or not seller.groups.filter(name="seller").exists()
        ):
            raise serializers.ValidationError(
                {"inhouse_seller": "Choose an active seller account."}
            )
        links = attrs.get("social_links", {})
        if not isinstance(links, dict) or any(
            not isinstance(v, str) or urlparse(v).scheme != "https"
            for v in links.values()
        ):
            raise serializers.ValidationError(
                {"social_links": "Social links must be HTTPS URLs."}
            )
        return attrs


class BroadcastSerializer(serializers.ModelSerializer):
    def get_delivery_counts(self, obj):
        from .campaign_delivery import delivery_counts

        return delivery_counts(obj)

    delivery_counts = serializers.SerializerMethodField()

    def validate_recipient_ids(self, value):
        import uuid

        if not isinstance(value, list) or len(value) > 1000:
            raise serializers.ValidationError("Choose up to 1000 customer IDs.")
        try:
            return list(dict.fromkeys(str(uuid.UUID(str(item))) for item in value))
        except ValueError as error:
            raise serializers.ValidationError("Invalid customer ID.") from error

    def validate_preference_category(self, value):
        from apps.engagement.preferences import CATEGORIES

        if value not in CATEGORIES:
            raise serializers.ValidationError("Invalid preference category.")
        return value

    class Meta:
        model = models.Broadcast
        fields = "__all__"
        read_only_fields = (
            "created_at",
            "updated_at",
            "started_at",
            "completed_at",
            "seller",
            "approved",
            "queue_completed_at",
            "rejection_reason",
        )

    def validate(self, attrs):
        from .campaign_delivery import validate_channel_content

        validate_channel_content(
            attrs.get("channel", getattr(self.instance, "channel", "in_app")),
            attrs.get("subject", getattr(self.instance, "subject", "")),
            attrs.get("body", getattr(self.instance, "body", "")),
        )
        if self.instance and self.instance.started_at and set(attrs) - {"is_active"}:
            raise serializers.ValidationError(
                "A started broadcast can only be paused. Create a new "
                "broadcast to change its content."
            )
        audience = attrs.get(
            "audience", getattr(self.instance, "audience", "customers")
        )
        channel = attrs.get("channel", getattr(self.instance, "channel", "in_app"))
        segments = attrs.get(
            "segments", self.instance.segments.all() if self.instance else []
        )
        recipients = attrs.get(
            "recipient_ids", getattr(self.instance, "recipient_ids", [])
        )
        if audience != "customers" and (segments or recipients):
            raise serializers.ValidationError(
                "Customer targeting requires the customers audience."
            )
        if audience == "newsletter" and channel != "email":
            raise serializers.ValidationError(
                "Newsletter campaigns require the email channel."
            )
        return attrs


class ContentPageSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.ContentPage
        fields = "__all__"
        read_only_fields = (
            "created_at",
            "updated_at",
            "click_count",
            "draft_data",
            "draft_updated_at",
        )


class StoreSettingsSerializer(serializers.ModelSerializer):
    def validate_storefront(self, value):
        from apps.storefront.composition import validate_composition

        from .policies import business_settings

        if not business_settings().seller_storefront_enabled:
            raise serializers.ValidationError(
                "Storefront customization is disabled by the administrator."
            )
        validate_composition(value)
        allowed = {
            "enabled",
            "slides",
            "promotions",
            "featured_product_ids",
            "heading",
            "show_categories",
            "autoplay",
            "slide_interval_seconds",
        }
        if set(value) - allowed:
            raise serializers.ValidationError(
                "Unsupported storefront configuration fields."
            )
        if "heading" in value and (
            not isinstance(value["heading"], str) or len(value["heading"]) > 180
        ):
            raise serializers.ValidationError(
                "Store heading must be at most 180 characters."
            )
        ids = value.get("featured_product_ids", [])
        if (
            not isinstance(ids, list)
            or len(ids) > 20
            or any(not isinstance(item, str) for item in ids)
        ):
            raise serializers.ValidationError("Select at most 20 featured products.")
        seller = getattr(self.instance, "seller", None)
        try:
            owned = {
                str(pk)
                for pk in Product.objects.filter(
                    seller=seller, status=Product.Status.APPROVED, pk__in=ids
                ).values_list("pk", flat=True)
            }
        except (ValueError, DjangoValidationError):
            raise serializers.ValidationError("Choose valid product IDs.") from None
        if set(ids) - owned:
            raise serializers.ValidationError(
                "Featured products must belong to your store and be approved."
            )
        return value

    class Meta:
        model = models.StoreSettings
        exclude = ("seller",)
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        start = attrs.get(
            "vacation_start", getattr(self.instance, "vacation_start", None)
        )
        end = attrs.get("vacation_end", getattr(self.instance, "vacation_end", None))
        if start and end and end <= start:
            raise serializers.ValidationError(
                {"vacation_end": "Choose a date after vacation starts."}
            )
        return attrs


class WalletEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = models.WalletEntry
        exclude = ("wallet",)
        read_only_fields = tuple(f.name for f in models.WalletEntry._meta.fields)


class WalletSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = models.Wallet
        fields = ("id", "user", "email", "currency", "balance", "points")
        read_only_fields = fields


class WalletAdjustmentSerializer(serializers.Serializer):
    user = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active=True)
    )
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    reason = serializers.CharField(min_length=3, max_length=300)
    idempotency_key = serializers.CharField(max_length=80)


class PointRedemptionSerializer(serializers.Serializer):
    points = serializers.IntegerField(min_value=1)
    idempotency_key = serializers.CharField(max_length=80)


class WholesalePriceSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.WholesalePrice
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")


class CouponSerializer(serializers.ModelSerializer):
    class Meta:
        model = Coupon
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        scope = attrs.get(
            "product_scope", getattr(self.instance, "product_scope", "all")
        )
        applies_to = attrs.get(
            "applies_to", getattr(self.instance, "applies_to", "merchandise")
        )
        products = attrs.get("products")
        if products is None:
            products = list(self.instance.products.all()) if self.instance else []
        seller = attrs.get("seller", getattr(self.instance, "seller", None))
        if scope == Coupon.ProductScope.SELECTED:
            if applies_to != "merchandise":
                raise serializers.ValidationError(
                    {
                        "product_scope": (
                            "Selected products apply to merchandise discounts only."
                        )
                    }
                )
            if not products:
                raise serializers.ValidationError(
                    {"products": "Select at least one product for this coupon."}
                )
            if seller and any(product.seller_id != seller.pk for product in products):
                raise serializers.ValidationError(
                    {"products": "Choose products owned by the issuing seller only."}
                )
        else:
            # Switching back to store/cart-wide eligibility clears obsolete targets.
            attrs["products"] = []
        kind = attrs.get(
            "discount_type", getattr(self.instance, "discount_type", "fixed")
        )
        value = attrs.get("value", getattr(self.instance, "value", 0))
        if kind == "percentage" and value > 100:
            raise serializers.ValidationError(
                {"value": "Percentage cannot exceed 100."}
            )
        return attrs


class SellerCouponSerializer(CouponSerializer):
    def validate(self, attrs):
        attrs["seller"] = self.context["request"].user
        attrs = super().validate(attrs)
        if attrs.get("cost_bearer", "seller") != "seller":
            raise serializers.ValidationError(
                {"cost_bearer": "Seller-issued coupons must be funded by the seller."}
            )
        attrs["cost_bearer"] = "seller"
        return attrs

    class Meta(CouponSerializer.Meta):
        read_only_fields = (*CouponSerializer.Meta.read_only_fields, "seller")


class PromotionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Promotion
        fields = "__all__"
        read_only_fields = (
            "owner",
            "approval_status",
            "review_note",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        start = attrs.get("daily_start", getattr(self.instance, "daily_start", None))
        end = attrs.get("daily_end", getattr(self.instance, "daily_end", None))
        if bool(start) != bool(end) or start and start == end:
            raise serializers.ValidationError(
                "Provide both distinct daily start and end times, or leave both blank."
            )
        if self.instance and self.instance.owner_id:
            products = attrs.get("products", self.instance.products.all())
            if attrs.get("scope", self.instance.scope) != "product" or any(
                p.seller_id != self.instance.owner_id for p in products
            ):
                raise serializers.ValidationError(
                    "Seller offers must target only their own products."
                )
        kind = attrs.get(
            "discount_type", getattr(self.instance, "discount_type", "fixed")
        )
        value = attrs.get("value", getattr(self.instance, "value", 0))
        if kind == "percentage" and value > 100:
            raise serializers.ValidationError(
                {"value": "Percentage cannot exceed 100."}
            )
        start = attrs.get("starts_at", getattr(self.instance, "starts_at", None))
        end = attrs.get("ends_at", getattr(self.instance, "ends_at", None))
        if start and end and end <= start:
            raise serializers.ValidationError(
                {"ends_at": "Choose an end after the start."}
            )
        return attrs


class CustomerProductSerializer(serializers.Serializer):
    product = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(status="approved")
    )


class CustomerVariantSerializer(serializers.Serializer):
    variant = serializers.PrimaryKeyRelatedField(
        queryset=ProductVariant.objects.filter(
            product__status="approved", is_active=True
        )
    )


class CustomerSellerSerializer(serializers.Serializer):
    seller = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(
            is_active=True, seller_profile__kyc_status="approved"
        )
    )


class MessageSerializer(serializers.ModelSerializer):
    sender_email = serializers.EmailField(source="sender.email", read_only=True)

    class Meta:
        model = models.Message
        fields = (
            "id",
            "conversation",
            "sender",
            "sender_email",
            "body",
            "read_at",
            "created_at",
        )
        read_only_fields = (
            "id",
            "conversation",
            "sender",
            "sender_email",
            "read_at",
            "created_at",
        )


class ConversationSerializer(serializers.ModelSerializer):
    customer_email = serializers.EmailField(source="customer.email", read_only=True)
    seller_email = serializers.EmailField(source="seller.email", read_only=True)

    class Meta:
        model = models.Conversation
        fields = (
            "id",
            "customer",
            "seller",
            "customer_email",
            "seller_email",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class WithdrawalMethodSerializer(serializers.ModelSerializer):
    def validate_field_schema(self, value):
        from .payment_fields import validate_field_schema

        return validate_field_schema(value)

    class Meta:
        model = models.WithdrawalMethod
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")


class WithdrawalSerializer(serializers.ModelSerializer):
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False)
    idempotency_key = serializers.CharField(max_length=80)

    def validate(self, attrs):
        from .payment_fields import validate_payment_details

        method = attrs.get("method", getattr(self.instance, "method", None))
        if method:
            attrs["payment_details"] = validate_payment_details(
                method.field_schema, attrs.get("payment_details", {})
            )
        return attrs

    class Meta:
        model = models.WithdrawalRequest
        fields = "__all__"
        read_only_fields = (
            "seller",
            "status",
            "admin_note",
            "payment_reference",
            "settlement",
            "method_snapshot",
            "created_at",
            "updated_at",
        )


class OfflineMethodSerializer(serializers.ModelSerializer):
    def validate_field_schema(self, value):
        from .payment_fields import validate_field_schema

        return validate_field_schema(value)

    class Meta:
        model = models.OfflinePaymentMethod
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")


class OfflineSubmissionSerializer(serializers.ModelSerializer):
    def validate(self, attrs):
        from .payment_fields import validate_payment_details

        method = attrs.get("method", getattr(self.instance, "method", None))
        if method:
            attrs["payment_details"] = validate_payment_details(
                method.field_schema, attrs.get("payment_details", {})
            )
            attrs["method_snapshot"] = method.field_schema
        return attrs

    class Meta:
        model = models.OfflinePaymentSubmission
        fields = "__all__"
        read_only_fields = (
            "status",
            "reviewed_by",
            "method_snapshot",
            "admin_note",
            "created_at",
            "updated_at",
        )


class DigitalAssetSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.DigitalAsset
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        if (
            self.instance
            and "variant" in attrs
            and attrs["variant"].pk != self.instance.variant_id
        ):
            raise serializers.ValidationError(
                {"variant": "Digital files cannot move to another variant."}
            )
        return attrs


class TopUpSerializer(serializers.ModelSerializer):
    idempotency_key = serializers.CharField(max_length=80)
    country = serializers.RegexField(r"^[A-Z]{2}$", write_only=True)
    provider = serializers.SlugRelatedField(
        slug_field="code",
        queryset=PaymentProvider.objects.filter(is_active=True).exclude(
            adapter_code="wallet"
        ),
    )

    class Meta:
        model = models.WalletTopUp
        exclude = ("user",)
        read_only_fields = (
            "currency",
            "bonus",
            "status",
            "provider_order_id",
            "provider_payment_id",
            "checkout_url",
            "created_at",
            "updated_at",
        )


class PosLineSerializer(serializers.Serializer):
    variant = serializers.PrimaryKeyRelatedField(
        queryset=ProductVariant.objects.filter(
            is_active=True, product__status="approved"
        )
    )
    quantity = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001")
    )


class PosCreateSerializer(serializers.Serializer):
    warehouse = serializers.PrimaryKeyRelatedField(
        queryset=Warehouse.objects.filter(is_active=True)
    )
    customer = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active=True, groups__name="customer"),
        required=False,
        allow_null=True,
    )
    items = PosLineSerializer(many=True, allow_empty=False, max_length=100)
    cash_received = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, default=Decimal(0)
    )
    payment_method = serializers.ChoiceField(
        choices=("cash", "card", "bank"), default="cash"
    )
    payment_reference = serializers.CharField(
        max_length=128, required=False, allow_blank=True, default=""
    )
    funds_received = serializers.BooleanField(default=False)
    held_cart = serializers.PrimaryKeyRelatedField(
        queryset=models.PosHeldCart.objects.all(), required=False, allow_null=True
    )
    idempotency_key = serializers.CharField(max_length=80)


class PosSaleSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(source="order.order_number", read_only=True)
    grand_total = serializers.DecimalField(
        source="order.grand_total", max_digits=14, decimal_places=2, read_only=True
    )
    currency = serializers.CharField(source="order.currency", read_only=True)

    class Meta:
        model = models.PosSale
        fields = "__all__"
        read_only_fields = tuple(f.name for f in models.PosSale._meta.fields)
