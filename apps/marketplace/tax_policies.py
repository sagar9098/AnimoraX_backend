from copy import copy
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.accounts.permissions import IsAdmin, IsSellerOrAdmin, IsUnrestrictedAdmin
from apps.catalogue.models import TaxCategory
from apps.common import api_serializers as serializers

from .api import AdminResource, EnvelopeMixin
from .models import NamedTax

CENT = Decimal("0.01")


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def applicable_taxes(candidates, country, state):
    country, state = country.casefold(), state.casefold().strip()
    selected = {}
    for tax in candidates:
        if not tax.is_active:
            continue
        if tax.country_code and tax.country_code.casefold() != country:
            continue
        if tax.state and tax.state.casefold().strip() != state:
            continue
        score = bool(tax.country_code) + 2 * bool(tax.state)
        if tax.code not in selected or score > selected[tax.code][0]:
            selected[tax.code] = (score, tax)
    return [tax for _, tax in selected.values()]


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
    return component_values(
        applicable_taxes(candidates, resolver.country, resolver.state)
    )


def component_values(taxes):
    return [
        {
            "code": tax.code,
            "name": tax.name,
            "rate": tax.rate,
            "included": tax.is_included or tax.payer == "seller",
            "payer": tax.payer,
        }
        for tax in taxes
    ]


def validate_tax_locations(candidates):
    countries = {"", *(tax.country_code for tax in candidates if tax.country_code)}
    for country in countries:
        states = {"", *(tax.state for tax in candidates if tax.country_code == country)}
        for state in states:
            total = sum(
                (tax.rate for tax in applicable_taxes(candidates, country, state)),
                Decimal(0),
            )
            if total > 100:
                raise ValidationError(
                    "Named tax rates applying together at one location cannot "
                    "exceed 100%."
                )


def product_tax_components(product, resolver, config):
    if config.tax_calculation_mode == "order":
        if not config.order_tax_category or not config.order_tax_category.is_active:
            from apps.carts.services.pricing import PricingError

            raise PricingError(
                "The order tax policy needs administrator configuration."
            )
        return tax_components(config.order_tax_category, resolver)
    if config.tax_calculation_mode == "product":
        candidates = list(product.taxes.all())
        if not any(tax.is_active for tax in candidates):
            from apps.carts.services.pricing import PricingError

            raise PricingError("Product taxes need to be configured before checkout.")
        validate_tax_locations(candidates)
        return component_values(
            applicable_taxes(candidates, resolver.country, resolver.state)
        )
    return tax_components(product.category.tax_category, resolver)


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
        candidate = copy(self.instance) if self.instance else NamedTax()
        for field, value in attrs.items():
            setattr(candidate, field, value)
        candidates = [*qs, candidate]
        validate_tax_locations(candidates)
        return attrs


class NamedTaxViewSet(AdminResource):
    permission_classes = (IsUnrestrictedAdmin,)
    serializer_class = NamedTaxSerializer
    queryset = NamedTax.objects.select_related("tax_category")
    search_fields = ("name", "code", "country_code", "state")

    def perform_create(self, serializer):
        self.save_tax(serializer)

    def perform_update(self, serializer):
        self.save_tax(serializer)

    def save_tax(self, serializer):
        with transaction.atomic():
            category = serializer.validated_data.get(
                "tax_category", getattr(serializer.instance, "tax_category", None)
            )
            TaxCategory.objects.select_for_update().get(pk=category.pk)
            serializer.validate(serializer.validated_data)
            serializer.save()


class ProductTaxSerializer(serializers.Serializer):
    taxes = serializers.PrimaryKeyRelatedField(
        queryset=NamedTax.objects.filter(is_active=True), many=True
    )

    def validate_taxes(self, value):
        if (
            not value
            or len(value) > 100
            or len({tax.pk for tax in value}) != len(value)
        ):
            raise ValidationError("Choose between 1 and 100 distinct active taxes.")
        keys = [
            (tax.code, tax.country_code, tax.state.casefold().strip()) for tax in value
        ]
        if len(keys) != len(set(keys)):
            raise ValidationError("Select only one tax per code and location.")
        validate_tax_locations(value)
        return value


class ProductTaxView(EnvelopeMixin, GenericAPIView):
    permission_classes = (IsSellerOrAdmin,)
    serializer_class = ProductTaxSerializer

    def product(self, request, product_id, *, lock=False):
        from apps.products.models import Product

        qs = Product.objects.select_for_update() if lock else Product.objects.all()
        if not IsAdmin().has_permission(request, self):
            qs = qs.filter(seller=request.user)
        return get_object_or_404(qs, pk=product_id)

    def get(self, request, product_id):
        from .policies import business_settings

        product = self.product(request, product_id)
        return Response(
            {
                "taxes": list(
                    product.taxes.filter(is_active=True).values_list("pk", flat=True)
                ),
                "mode": business_settings().tax_calculation_mode,
                "choices": list(
                    NamedTax.objects.filter(is_active=True)
                    .order_by("code", "country_code", "state")
                    .values(
                        "id",
                        "name",
                        "code",
                        "rate",
                        "country_code",
                        "state",
                    )
                ),
            }
        )

    @transaction.atomic
    def patch(self, request, product_id):
        from apps.products.services.workflow import record_product_event

        from .models import BusinessSettings

        config = get_object_or_404(BusinessSettings.objects.select_for_update(), pk=1)
        product = self.product(request, product_id, lock=True)
        if not IsAdmin().has_permission(request, self):
            if config.tax_calculation_mode != "product":
                raise ValidationError(
                    "Product-wise taxation is disabled by the administrator."
                )
            if product.status not in ("draft", "rejected"):
                raise PermissionDenied(
                    "Edit taxes on a draft or rejected product before review."
                )
        form = self.get_serializer(data=request.data)
        form.is_valid(raise_exception=True)
        product.taxes.set(form.validated_data["taxes"])
        product.save(update_fields=("updated_at",))
        record_product_event(
            product=product,
            actor=request.user,
            action="update",
            requested_ip=request.META.get("REMOTE_ADDR"),
            details={"fields": ["taxes"]},
        )
        return Response({"taxes": [tax.pk for tax in form.validated_data["taxes"]]})
