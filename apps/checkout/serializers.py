from apps.carts.models import Cart
from apps.common import api_serializers as serializers

from .models import Address, CheckoutQuote, CheckoutSellerQuote


class AddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = Address
        fields = (
            "id",
            "label",
            "recipient_name",
            "mobile_number",
            "address_line_1",
            "address_line_2",
            "landmark",
            "city",
            "state",
            "postal_code",
            "country_code",
            "is_default",
            "latitude",
            "longitude",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_mobile_number(self, value):
        if (
            not value.startswith("+")
            or not value[1:].isdigit()
            or not 8 <= len(value[1:]) <= 15
        ):
            raise serializers.ValidationError(
                "Use an E.164 mobile number such as +919876543210."
            )
        return value


class CheckoutSellerQuoteSerializer(serializers.ModelSerializer):
    shipping_choice = serializers.SerializerMethodField()

    def get_shipping_choice(self, obj):
        if not obj.shipping_quote_id:
            return ""
        return str(obj.shipping_quote.method_id or obj.shipping_quote.provider_id)

    seller_email = serializers.EmailField(source="seller.email", read_only=True)
    shipping_quote_id = serializers.UUIDField(
        source="shipping_quote.id",
        read_only=True,
        allow_null=True,
    )
    provider_code = serializers.CharField(
        source="shipping_quote.provider.code",
        read_only=True,
        allow_null=True,
    )
    estimated_days = serializers.IntegerField(
        source="shipping_quote.estimated_days",
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = CheckoutSellerQuote
        fields = (
            "id",
            "seller",
            "seller_email",
            "warehouse",
            "shipping_quote_id",
            "shipping_options",
            "shipping_choice",
            "provider_code",
            "estimated_days",
            "merchandise_subtotal",
            "discount_total",
            "tax_total",
            "shipping_total",
            "grand_total",
        )


class CheckoutQuoteSerializer(serializers.ModelSerializer):
    seller_quotes = CheckoutSellerQuoteSerializer(many=True, read_only=True)

    class Meta:
        model = CheckoutQuote
        fields = (
            "id",
            "cart",
            "address",
            "address_snapshot",
            "billing_address_snapshot",
            "pricing_snapshot",
            "currency",
            "subtotal",
            "discount_total",
            "tax_total",
            "shipping_total",
            "grand_total",
            "payment_method",
            "status",
            "expires_at",
            "seller_quotes",
            "created_at",
        )
        read_only_fields = fields


class CheckoutQuoteRequestSerializer(serializers.Serializer):
    currency = serializers.RegexField(r"^[A-Z]{3}$", required=False)
    shipping_choices = serializers.DictField(
        child=serializers.CharField(max_length=64), required=False, default=dict
    )
    address = serializers.PrimaryKeyRelatedField(queryset=Address.objects.all())
    billing_address = serializers.PrimaryKeyRelatedField(
        queryset=Address.objects.all(), required=False, allow_null=True
    )
    payment_method = serializers.ChoiceField(
        choices=("online", "cod", "wallet", "offline")
    )

    def active_cart(self):
        request = self.context["request"]
        try:
            return Cart.objects.select_related("coupon", "user").get(
                user=request.user,
                status=Cart.Status.ACTIVE,
            )
        except Cart.DoesNotExist as error:
            raise serializers.ValidationError(
                {"cart": "Create an active customer cart first."}
            ) from error
