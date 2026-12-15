import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from apps.products.models import Product, ProductVariant


class StorefrontLanguageSettings(models.Model):
    default_locale = models.CharField(max_length=16, default="en")
    enabled_locales = models.JSONField(default=list)


class StorefrontBranding(models.Model):
    currency = models.CharField(max_length=3, default="INR")
    name = models.CharField(max_length=100, blank=True)
    seo_title = models.CharField(max_length=120, blank=True)
    seo_description = models.CharField(max_length=320, blank=True)
    logo = models.BinaryField(default=bytes, editable=False)
    cdn_enabled = models.BooleanField(default=False)
    sakura_rain_enabled = models.BooleanField(default=False)
    christmas_enabled = models.BooleanField(default=False)
    new_year_enabled = models.BooleanField(default=False)
    effect_settings = models.JSONField(default=dict, blank=True)
    cdn_base_url = models.URLField(max_length=500, blank=True)


class GiftCampaign(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=180)
    slug = models.SlugField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    seo_title = models.CharField(max_length=200, blank=True)
    seo_description = models.CharField(max_length=320, blank=True)
    seo_keywords = models.CharField(max_length=500, blank=True)
    products = models.ManyToManyField(
        Product, blank=True, related_name="gift_campaigns"
    )
    discount_enabled = models.BooleanField(default=False)
    discount_type = models.CharField(
        max_length=16,
        choices=(("percentage", "Percentage"), ("fixed", "Fixed amount")),
        default="percentage",
    )
    discount_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    promotion = models.OneToOneField(
        "promotions.Promotion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="gift_campaign",
    )
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    is_published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at",)
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_value__gte=0), name="gift_discount_nonnegative"
            ),
            models.CheckConstraint(
                condition=Q(discount_type="fixed") | Q(discount_value__lte=100),
                name="gift_percentage_valid",
            ),
            models.CheckConstraint(
                condition=Q(starts_at__isnull=True)
                | Q(ends_at__isnull=True)
                | Q(ends_at__gt=F("starts_at")),
                name="gift_schedule_valid",
            ),
        ]


class HomepageSection(models.Model):
    class Type(models.TextChoices):
        HERO_SLIDER = "hero_slider", "Hero slider"
        CATEGORY_GRID = "category_grid", "Category grid"
        PRODUCT_CAROUSEL = "product_carousel", "Product carousel"
        PRODUCT_GRID = "product_grid", "Product grid"
        FLASH_SALE = "flash_sale", "Flash sale"
        TOP_BRANDS = "top_brands", "Top brands"
        BEST_SELLERS = "best_sellers", "Best sellers"
        NEW_ARRIVALS = "new_arrivals", "New arrivals"
        RECOMMENDED = "recommended", "Recommended products"
        RECENTLY_VIEWED = "recently_viewed", "Recently viewed"
        ADVERTISEMENT = "advertisement", "Advertisement banner"
        VIDEO = "video", "Video banner"
        PROMOTIONAL_STRIP = "promotional_strip", "Promotional strip"
        CUSTOM = "custom", "Custom content"

    class Audience(models.TextChoices):
        ALL = "all", "All visitors"
        GUEST = "guest", "Guests"
        CUSTOMER = "customer", "Authenticated customers"

    class Platform(models.TextChoices):
        ALL = "all", "All platforms"
        WEB = "web", "Web"
        MOBILE = "mobile", "Mobile"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    section_type = models.CharField(max_length=32, choices=Type.choices)
    title = models.CharField(max_length=180, blank=True)
    subtitle = models.CharField(max_length=300, blank=True)
    layout = models.CharField(max_length=64, blank=True)
    content_source = models.JSONField(default=dict, blank=True)
    configuration = models.JSONField(default=dict, blank=True)
    item_limit = models.PositiveSmallIntegerField(default=12)
    sort_order = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    audience = models.CharField(
        max_length=16,
        choices=Audience.choices,
        default=Audience.ALL,
    )
    platform = models.CharField(
        max_length=16,
        choices=Platform.choices,
        default=Platform.ALL,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sort_order", "created_at")
        constraints = [
            models.CheckConstraint(
                condition=Q(item_limit__gte=1) & Q(item_limit__lte=100),
                name="store_home_item_limit_valid",
            ),
            models.CheckConstraint(
                condition=Q(starts_at__isnull=True)
                | Q(ends_at__isnull=True)
                | Q(ends_at__gte=F("starts_at")),
                name="store_home_schedule_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("is_active", "platform", "audience", "sort_order"),
                name="store_home_public_idx",
            )
        ]

    def __str__(self):
        return self.title or self.get_section_type_display()


class Wishlist(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="wishlist",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Wishlist for {self.user}"


class WishlistItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    wishlist = models.ForeignKey(
        Wishlist,
        on_delete=models.CASCADE,
        related_name="items",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="wishlist_items",
    )
    preferred_variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.SET_NULL,
        related_name="wishlist_items",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("wishlist", "product"),
                name="store_wishlist_product_uniq",
            )
        ]

    def clean(self):
        super().clean()
        if (
            self.preferred_variant_id
            and self.preferred_variant.product_id != self.product_id
        ):
            raise ValidationError(
                {"preferred_variant": "The variant must belong to the product."}
            )

    def __str__(self):
        return f"{self.wishlist.user} - {self.product}"


class RecentlyViewed(models.Model):
    view_count = models.PositiveIntegerField(default=1)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recently_viewed_products",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="recent_views",
    )
    viewed_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-viewed_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("user", "product"),
                name="store_recent_user_product_uniq",
            )
        ]
        indexes = [
            models.Index(
                fields=("user", "viewed_at"),
                name="store_recent_user_time_idx",
            )
        ]

    def __str__(self):
        return f"{self.user} viewed {self.product}"
