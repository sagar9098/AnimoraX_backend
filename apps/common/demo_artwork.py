"""Repeatable demo artwork mapping. Merchant uploads remain untouched."""

from django.db import transaction

BASE_SLUGS = (
    "beauty-botanical-face-mist",
    "beauty-clarifying-clay-mask",
    "beauty-daily-hydration-serum",
    "beauty-gentle-gel-cleanser",
    "beauty-mineral-spf-50-sunscreen",
    "beauty-nourishing-body-lotion",
    "beauty-overnight-renewal-cream",
    "beauty-repair-hair-mask",
    "beauty-signature-eau-de-parfum",
    "beauty-velvet-matte-lip-colour",
    "electronics-arc-bluetooth-speaker",
    "electronics-beam-portable-projector",
    "electronics-flow-wireless-mouse",
    "electronics-halo-desk-lamp",
    "electronics-link-usb-c-hub",
    "electronics-nova-mechanical-keyboard",
    "electronics-orbit-smart-watch",
    "electronics-pulse-wireless-headphones",
    "electronics-snap-instant-camera",
    "electronics-volt-power-bank",
    "fashion-canvas-weekender-bag",
    "fashion-classic-aviator-sunglasses",
    "fashion-essential-cotton-shirt",
    "fashion-everyday-classic-sneakers",
    "fashion-lightweight-bomber-jacket",
    "fashion-minimal-leather-wallet",
    "fashion-premium-everyday-tote",
    "fashion-relaxed-denim-jacket",
    "fashion-soft-knit-cardigan",
    "fashion-tailored-straight-trousers",
    "grocery-artisan-dark-chocolate",
    "grocery-cold-pressed-olive-oil",
    "grocery-himalayan-pink-salt",
    "grocery-natural-peanut-butter",
    "grocery-organic-green-tea",
    "grocery-premium-basmati-rice",
    "grocery-raw-forest-honey",
    "grocery-roasted-almond-mix",
    "grocery-single-origin-coffee",
    "grocery-wholegrain-breakfast-oats",
    "home-ambient-table-lamp",
    "home-arch-wall-mirror",
    "home-cotton-throw-blanket",
    "home-handwoven-storage-basket",
    "home-linen-cushion-cover-set",
    "home-minimal-wall-clock",
    "home-oak-bedside-table",
    "home-scented-soy-candle",
    "home-stoneware-dinner-set",
    "home-textured-ceramic-vase",
    "sports-adjustable-dumbbell-set",
    "sports-all-court-basketball",
    "sports-foam-recovery-roller",
    "sports-insulated-sports-bottle",
    "sports-lightweight-gym-duffel",
    "sports-performance-yoga-mat",
    "sports-professional-badminton-set",
    "sports-quick-dry-training-tee",
    "sports-running-waist-belt",
    "sports-training-resistance-bands",
)
ORIGINAL_ARTWORK = (
    "style-edit-sunday-soft-knit-cardigan",
    "style-edit-off-duty-denim-jacket",
    "style-edit-daybreak-everyday-sneakers",
    "style-edit-the-weekend-carryall",
    "style-edit-city-edit-aviator-sunglasses",
    "style-edit-the-everyday-cotton-shirt",
    "style-edit-studio-straight-leg-trousers",
    "style-edit-the-daily-tote",
    "showcase-everyday-planner",
    "home-ambient-table-lamp",
    "electronics-flow-wireless-mouse",
    "electronics-volt-power-bank",
    "electronics-link-usb-c-hub",
    "fashion-classic-aviator-sunglasses",
    "beauty-gentle-gel-cleanser",
    "beauty-mineral-spf-50-sunscreen",
    "beauty-repair-hair-mask",
    "beauty-botanical-face-mist",
    "beauty-clarifying-clay-mask",
    "home-minimal-wall-clock",
    "grocery-artisan-dark-chocolate",
    "grocery-premium-basmati-rice",
    "grocery-natural-peanut-butter",
    "sports-training-resistance-bands",
    "sports-all-court-basketball",
)


@transaction.atomic
def refresh_demo_artwork():
    from apps.products.models import Product, ProductImage

    updated = 0
    for product in Product.objects.select_for_update().filter(
        slug__in=set(BASE_SLUGS) | set(ORIGINAL_ARTWORK)
    ):
        images = product.images.filter(variant__isnull=True)
        if images.exclude(
            asset__isnull=True, image_url__startswith="/images/products/"
        ).exists():
            continue
        filename = (
            "demo-" + product.slug + ".svg"
            if product.slug in ORIGINAL_ARTWORK
            else product.slug + ".webp"
        )
        url = "/images/products/" + filename
        image = (
            images.filter(image_url=url).first()
            or images.order_by("sort_order", "created_at").first()
        )
        images.update(is_primary=False)
        image = image or ProductImage(product=product)
        image.image_url, image.alt_text = url, product.name
        image.is_primary, image.sort_order = True, 0
        image.save()
        images.exclude(pk=image.pk).delete()
        updated += 1
    from apps.common.api_cache import invalidate

    invalidate("public")
    return updated
