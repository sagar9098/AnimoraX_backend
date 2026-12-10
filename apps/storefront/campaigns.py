from copy import deepcopy

from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.viewsets import ReadOnlyModelViewSet

from apps.carts.services.pricing import active_promotions
from apps.catalogue.pagination import CataloguePageNumberPagination
from apps.common import api_serializers as serializers
from apps.inventory.models import Inventory
from apps.marketplace.api import AdminResource, EnvelopeMixin
from apps.products.models import Product, ProductVariant
from apps.products.views import PublicProductViewSet
from apps.promotions.models import Promotion

from .models import GiftCampaign, StorefrontBranding
from .serializers import ProductCardSerializer


def sync_campaign_discount(campaign):
    active = campaign.is_published and campaign.discount_enabled
    if not active and not campaign.promotion_id:
        return
    values = dict(
        name=campaign.title,
        scope="product",
        discount_type=campaign.discount_type,
        value=campaign.discount_value or 1,
        is_active=active,
        starts_at=campaign.starts_at,
        ends_at=campaign.ends_at,
        approval_status="approved",
        is_stackable=False,
        minimum_quantity="0.001",
    )
    if campaign.promotion_id:
        promotion = campaign.promotion
        for name, value in values.items():
            setattr(promotion, name, value)
        promotion.save()
    else:
        promotion = Promotion.objects.create(**values)
        campaign.promotion = promotion
        campaign.save(update_fields=("promotion",))
    promotion.products.set(campaign.products.all())


def update_campaign_links(previous_slug, new_slug):
    if previous_slug == new_slug:
        return
    branding = StorefrontBranding.objects.select_for_update().filter(pk=1).first()
    if not branding:
        return
    config = deepcopy(branding.effect_settings)
    changed = False
    for effect in config.values():
        if not isinstance(effect, dict):
            continue
        for key in ("hero_href", "ribbon_href"):
            if effect.get(key) == f"/campaigns/{previous_slug}":
                effect[key] = f"/campaigns/{new_slug}"
                changed = True
    if changed:
        branding.effect_settings = config
        branding.save(update_fields=("effect_settings",))


class GiftCampaignSerializer(serializers.ModelSerializer):
    products = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.filter(status="approved"), many=True, required=False
    )
    page_path = serializers.SerializerMethodField()

    class Meta:
        model = GiftCampaign
        fields = (
            "id",
            "title",
            "slug",
            "description",
            "seo_title",
            "seo_description",
            "seo_keywords",
            "products",
            "discount_enabled",
            "discount_type",
            "discount_value",
            "starts_at",
            "ends_at",
            "is_published",
            "page_path",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "page_path", "created_at", "updated_at")
        extra_kwargs = {"description": {"max_length": 5000}}

    def validate_slug(self, value):
        value = value.lower()
        duplicates = GiftCampaign.objects.filter(slug=value)
        if self.instance:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError("A campaign already uses this URL slug.")
        return value

    def get_page_path(self, campaign):
        return f"/campaigns/{campaign.slug}"

    def validate(self, attrs):
        current = self.instance

        def value(name, default=None):
            return attrs.get(name, getattr(current, name, default))

        products = attrs.get("products", current.products.all() if current else [])
        if len(products) > 100:
            raise serializers.ValidationError(
                {"products": "Choose at most 100 products."}
            )
        if value("is_published", False) and not products:
            raise serializers.ValidationError(
                {"products": "Choose products before publishing."}
            )
        amount = value("discount_value", 0)
        if amount < 0 or value("discount_enabled", False) and amount <= 0:
            raise serializers.ValidationError(
                {"discount_value": "An enabled discount must be greater than zero."}
            )
        if value("discount_type", "percentage") == "percentage" and amount > 100:
            raise serializers.ValidationError(
                {"discount_value": "Percentage cannot exceed 100."}
            )
        start, end = value("starts_at"), value("ends_at")
        if start and end and end <= start:
            raise serializers.ValidationError({"ends_at": "End must be after start."})
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        campaign = super().create(validated_data)
        sync_campaign_discount(campaign)
        return campaign

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = GiftCampaign.objects.select_for_update().get(pk=instance.pk)
        previous_slug = instance.slug
        campaign = super().update(instance, validated_data)
        sync_campaign_discount(campaign)
        update_campaign_links(previous_slug, campaign.slug)
        return campaign


class AdminGiftCampaignViewSet(AdminResource):
    pagination_class = CataloguePageNumberPagination
    serializer_class = GiftCampaignSerializer
    queryset = GiftCampaign.objects.select_related("promotion").prefetch_related(
        "products"
    )
    search_fields = ("title", "slug")

    @transaction.atomic
    def perform_destroy(self, instance):
        if instance.promotion_id:
            Promotion.objects.filter(pk=instance.promotion_id).update(is_active=False)
        instance.delete()


class PublicCampaignSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = GiftCampaign
        fields = (
            "title",
            "slug",
            "description",
            "seo_title",
            "seo_description",
            "seo_keywords",
            "updated_at",
        )


class PublicCampaignSerializer(PublicCampaignSummarySerializer):
    products = serializers.SerializerMethodField()
    offer = serializers.SerializerMethodField()

    class Meta(PublicCampaignSummarySerializer.Meta):
        fields = (*PublicCampaignSummarySerializer.Meta.fields, "products", "offer")

    def get_offer(self, campaign):
        if (
            not campaign.promotion_id
            or not active_promotions().filter(pk=campaign.promotion_id).exists()
        ):
            return None
        return {
            "discount_type": campaign.discount_type,
            "value": campaign.discount_value,
        }

    def get_products(self, campaign):
        # Reuse catalogue visibility rules and bounded stock prefetch.
        products = (
            PublicProductViewSet()
            .get_queryset()
            .filter(pk__in=campaign.products.values("pk"))
        )
        products = products.prefetch_related(
            Prefetch(
                "variants",
                queryset=ProductVariant.objects.filter(is_active=True).prefetch_related(
                    Prefetch(
                        "inventory_balances",
                        queryset=Inventory.objects.filter(warehouse__is_active=True),
                        to_attr="card_inventory",
                    )
                ),
                to_attr="card_variants",
            )
        )
        return ProductCardSerializer(
            products.order_by("name")[:100], many=True, context=self.context
        ).data


class PublicGiftCampaignViewSet(EnvelopeMixin, ReadOnlyModelViewSet):
    pagination_class = CataloguePageNumberPagination
    permission_classes = (AllowAny,)
    authentication_classes = ()
    lookup_field = "slug"
    lookup_value_regex = "[-a-zA-Z0-9_]+"
    filter_backends = ()

    def get_serializer_class(self):
        return (
            PublicCampaignSummarySerializer
            if self.action == "list"
            else PublicCampaignSerializer
        )

    def get_queryset(self):
        now = timezone.now()
        return (
            GiftCampaign.objects.filter(is_published=True)
            .filter(Q(starts_at__isnull=True) | Q(starts_at__lte=now))
            .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
        )
