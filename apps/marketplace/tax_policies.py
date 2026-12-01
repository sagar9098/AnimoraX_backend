from decimal import ROUND_HALF_UP, Decimal

from apps.accounts.permissions import IsUnrestrictedAdmin
from apps.common import api_serializers as serializers

from .api import AdminResource
from .models import NamedTax

CENT = Decimal("0.01")


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def tax_components(category, resolver):
    if not category or not category.is_active:
        return []
    candidates = list(category.named_taxes.filter(is_active=True))
    if not candidates:
        return [
            {
                "code": category.code,
                "name": category.name,
                "rate": resolver.rate_for(category),
                "included": False,
            }
        ]
    selected = {}
    for tax in candidates:
        if tax.country_code and tax.country_code.casefold() != resolver.country:
            continue
        if tax.state and tax.state.casefold().strip() != resolver.state:
            continue
        score = bool(tax.country_code) + 2 * bool(tax.state)
        if tax.code not in selected or score > selected[tax.code][0]:
            selected[tax.code] = (score, tax)
    return [
        {
            "code": tax.code,
            "name": tax.name,
            "rate": tax.rate,
            "included": tax.is_included or tax.payer == "seller",
            "payer": tax.payer,
        }
        for _, tax in selected.values()
    ]


def price_tax_line(line, coupon_share, components):
    included_rate = sum(
        (tax["rate"] for tax in components if tax["included"]), Decimal(0)
    )
    divisor = 1 + included_rate / 100
    gross_base = max(Decimal(0), line["net_before_coupon"] - coupon_share)
    net_base = money(gross_base / divisor)
    included_total = gross_base - net_base
    old_subtotal = line["subtotal"]
    line["subtotal"] = money(old_subtotal / divisor)
    line["promotion_discount"] = money(line["promotion_discount"] / divisor)
    if included_rate and line.get("applied_promotions"):
        allocated_discount = Decimal(0)
        for index, promotion in enumerate(line["applied_promotions"]):
            amount = (
                line["promotion_discount"] - allocated_discount
                if index == len(line["applied_promotions"]) - 1
                else min(
                    line["promotion_discount"] - allocated_discount,
                    money(promotion["amount"] / divisor),
                )
            )
            promotion["amount"] = amount
            allocated_discount += amount
    # Assign rounding to the coupon share so the line balances exactly.
    coupon = line["subtotal"] - line["promotion_discount"] - net_base
    if coupon < 0:
        line["promotion_discount"] += coupon
        coupon = Decimal(0)
    line["coupon_discount"] = coupon
    line["unit_price"] = money(line["unit_price"] / divisor)
    line["net_before_coupon"] = line["subtotal"] - line["promotion_discount"]
    snapshot = []
    included = [tax for tax in components if tax["included"]]
    allocated = Decimal(0)
    for tax in components:
        if tax["included"]:
            amount = (
                included_total - allocated
                if tax is included[-1]
                else money(net_base * tax["rate"] / 100)
            )
            allocated += amount
        else:
            amount = money(net_base * tax["rate"] / 100)
        snapshot.append(
            {
                "code": tax["code"],
                "name": tax["name"],
                "rate": str(tax["rate"]),
                "included": tax["included"],
                "payer": tax.get("payer", "customer"),
                "amount": str(amount),
            }
        )
    line["tax_rate"] = sum((tax["rate"] for tax in components), Decimal(0))
    line["tax"] = sum((Decimal(tax["amount"]) for tax in snapshot), Decimal(0))
    line["tax_components"] = snapshot
    line["total"] = money(net_base + line["tax"])


class NamedTaxSerializer(serializers.ModelSerializer):
    class Meta:
        model = NamedTax
        fields = "__all__"
        read_only_fields = ("created_at", "updated_at")

    def validate(self, attrs):
        if attrs.get("state", getattr(self.instance, "state", "")) and not attrs.get(
            "country_code", getattr(self.instance, "country_code", "")
        ):
            raise serializers.ValidationError(
                {"country_code": "Choose a country for a state-specific tax."}
            )
        category = attrs.get(
            "tax_category", getattr(self.instance, "tax_category", None)
        )
        qs = NamedTax.objects.filter(tax_category=category, is_active=True)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        # OrderItem.tax_rate is bounded at 100%: keep aggregate configurations valid.
        from django.db.models import Sum

        if (qs.aggregate(total=Sum("rate"))["total"] or Decimal(0)) + attrs.get(
            "rate", getattr(self.instance, "rate", 0)
        ) > 100:
            raise serializers.ValidationError(
                "The category's combined named tax rates cannot exceed 100%."
            )
        return attrs


class NamedTaxViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = NamedTaxSerializer
    queryset = NamedTax.objects.select_related("tax_category")
    search_fields = ("name", "code", "country_code", "state")
