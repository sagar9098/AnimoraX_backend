from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read
from apps.storefront.currency import get_store_currency

from .api import AdminResource, EnvelopeMixin
from .models import CurrencyRate, FundingBonusCampaign
from .policies import business_settings


def funding_bonus(amount, currency, at=None):
    at = at or timezone.now()
    campaign = FundingBonusCampaign.objects.filter(
        is_active=True,
        currency=currency,
        starts_at__lte=at,
        ends_at__gt=at,
        minimum_amount__lte=amount,
    ).first()
    if campaign:
        bonus = (
            campaign.value
            if campaign.bonus_type == "fixed"
            else amount * campaign.value / 100
        )
        if campaign.maximum_bonus is not None:
            bonus = min(bonus, campaign.maximum_bonus)
        return bonus.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return (amount * business_settings().wallet_topup_bonus_percent / 100).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


class CurrencyRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = CurrencyRate
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        base = attrs.get("base_currency", getattr(self.instance, "base_currency", ""))
        code = attrs.get("code", getattr(self.instance, "code", ""))
        rate = attrs.get("rate", getattr(self.instance, "rate", Decimal(1)))
        if base == code and rate != 1:
            raise serializers.ValidationError(
                {"rate": "The base currency rate must be 1."}
            )
        enabled = attrs.get(
            "checkout_enabled", getattr(self.instance, "checkout_enabled", False)
        )
        precision = attrs.get(
            "decimal_places", getattr(self.instance, "decimal_places", 2)
        )
        if enabled and precision != 2:
            raise serializers.ValidationError(
                "Online checkout requires two decimal places."
            )
        return attrs


class CurrencyAdminViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = CurrencyRateSerializer
    queryset = CurrencyRate.objects.all()
    search_fields = ("code", "base_currency", "name")


@cached_read(list="currencies", retrieve="currencies")
class CurrencyListViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    serializer_class = CurrencyRateSerializer
    http_method_names = ("get", "head", "options")

    def get_queryset(self):
        from .currency_conversion import conversion_settings

        if not conversion_settings().enabled:
            return CurrencyRate.objects.none()
        return CurrencyRate.objects.filter(
            base_currency=get_store_currency(), is_active=True
        )


class CurrencyConversionSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=16, decimal_places=4, min_value=0)
    currency = serializers.RegexField(r"^[A-Z]{3}$")


class CurrencyQuoteView(EnvelopeMixin, APIView):
    permission_classes = (AllowAny,)
    serializer_class = CurrencyConversionSerializer

    def get(self, request):
        serializer = self.serializer_class(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        from .currency_conversion import conversion_settings

        base = get_store_currency()
        if data["currency"] != base and not conversion_settings().enabled:
            raise serializers.ValidationError("Currency conversion is disabled.")
        if data["currency"] == base:
            rate, precision = Decimal(1), 2
        else:
            entry = CurrencyRate.objects.filter(
                base_currency=base, code=data["currency"], is_active=True
            ).first()
            if not entry:
                raise serializers.ValidationError(
                    {"currency": "This display currency is not available."}
                )
            rate, precision = entry.rate, entry.decimal_places
        value = (data["amount"] * rate).quantize(
            Decimal(10) ** -precision, rounding=ROUND_HALF_UP
        )
        return Response(
            {
                "base_currency": base,
                "currency": data["currency"],
                "amount": str(value),
                "rate": str(rate),
                "checkout_currency": base,
            }
        )


class BonusCampaignSerializer(serializers.ModelSerializer):
    class Meta:
        model = FundingBonusCampaign
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        start = attrs.get("starts_at", getattr(self.instance, "starts_at", None))
        end = attrs.get("ends_at", getattr(self.instance, "ends_at", None))
        if start and end and end <= start:
            raise serializers.ValidationError("The end must be after the start.")
        kind = attrs.get("bonus_type", getattr(self.instance, "bonus_type", ""))
        value = attrs.get("value", getattr(self.instance, "value", 0))
        if kind == "percentage" and value > 100:
            raise serializers.ValidationError(
                {"value": "Percentage cannot exceed 100."}
            )
        return attrs


class BonusCampaignViewSet(AdminResource):
    serializer_class = BonusCampaignSerializer
    queryset = FundingBonusCampaign.objects.all()
    search_fields = ("name", "currency")
