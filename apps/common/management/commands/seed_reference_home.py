"""Install the two extra sample products requested for the reference homepage."""

from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.inventory.models import Inventory, Warehouse
from apps.marketplace.models import StoreSettings
from apps.products.models import Product, ProductImage, ProductVariant
from apps.storefront.models import HomepageSection


class Command(BaseCommand):
    help = "Add reference demo products and choose the five homepage deal cards."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "This sample catalogue command is only available in development."
            )
        for slug, name, category, price, mrp, image, weight in [
            (
                "reference-wireless-earbuds",
                "Wireless Earbuds",
                "electronics",
                "2499",
                "3299",
                "wireless-earbuds.jpg",
                "0.15",
            ),
            (
                "reference-travel-backpack",
                "Travel Backpack",
                "fashion",
                "1999",
                "2499",
                "travel-backpack.jpg",
                "0.65",
            ),
        ]:
            source_slug = (
                "electronics-pulse-wireless-headphones"
                if category == "electronics"
                else "fashion-canvas-weekender-bag"
            )
            source = (
                Product.objects.filter(status="approved", slug=source_slug)
                .select_related("category", "base_unit")
                .first()
            )
            if not source:
                raise CommandError(f"Seed the {category} demo catalogue first.")
            product, created = Product.objects.get_or_create(
                seller=source.seller,
                slug=slug,
                defaults={
                    "name": name,
                    "category": source.category,
                    "base_unit": source.base_unit,
                    ("short_description"): (
                        "A considered everyday essential from the AnimoraX demo "
                        "collection."
                    ),
                    ("description"): (
                        f"{name} from our sample catalogue. "
                        "Product photography is illustrative demo content."
                    ),
                    "status": "approved",
                },
            )
            variant, _ = ProductVariant.objects.get_or_create(
                product=product,
                sku=slug.upper(),
                defaults={
                    "title": "Standard",
                    "selling_price": Decimal(price),
                    "mrp": Decimal(mrp),
                    "is_default": True,
                    "weight": Decimal(weight),
                },
            )
            if created:
                ProductImage.objects.create(
                    product=product,
                    image_url=f"/images/home/{image}",
                    alt_text=name,
                    is_primary=True,
                )
                warehouse = Warehouse.objects.filter(
                    seller=source.seller, is_active=True
                ).first()
                if not warehouse:
                    raise CommandError(
                        f"No active warehouse for {category} demo seller."
                    )
                Inventory.objects.create(
                    warehouse=warehouse, variant=variant, on_hand_quantity=50
                )
        slugs = [
            "reference-wireless-earbuds",
            "electronics-orbit-smart-watch",
            "fashion-everyday-classic-sneakers",
            "reference-travel-backpack",
            "electronics-pulse-wireless-headphones",
        ]
        ids = [
            str(pk)
            for pk in Product.objects.filter(
                slug__in=slugs, status="approved"
            ).values_list("pk", flat=True)
        ]
        section = HomepageSection.objects.filter(
            configuration__seed_key="reference-top-deals"
        ).first()
        if section and not section.content_source.get("product_ids"):
            section.content_source = {"ordering": "name", "product_ids": ids}
            section.save(update_fields=("content_source", "updated_at"))
        for source_slug in (
            "electronics-pulse-wireless-headphones",
            "fashion-canvas-weekender-bag",
        ):
            source = Product.objects.select_related("seller").get(slug=source_slug)
            store, _ = StoreSettings.objects.get_or_create(seller=source.seller)
            if store.storefront:
                continue
            electronic = source.category.slug == "electronics"
            featured = list(
                Product.objects.filter(
                    seller=source.seller,
                    status="approved",
                    slug__startswith="electronics-" if electronic else "fashion-",
                )
                .order_by("name")
                .values_list("pk", flat=True)[:5]
            )
            store.storefront = {
                "enabled": True,
                "heading": "The store edit",
                "show_categories": True,
                "autoplay": True,
                "slide_interval_seconds": 6,
                "featured_product_ids": [str(pk) for pk in featured],
                "slides": [
                    {
                        "title": "Good sound. Better days."
                        if electronic
                        else "Style for your everyday",
                        ("description"): (
                            "Explore our latest collection and find your next everyday "
                            "favourite."
                        ),
                        "image_url": "/images/home/headphones.jpg"
                        if electronic
                        else "/images/animorax-editorial-hero.webp",
                        "dark_image_url": "/images/home/headphones-dark.jpg"
                        if electronic
                        else "",
                        "href": "#store-products",
                        "cta_label": "Explore the store",
                    },
                    {
                        "title": "Find your next favourite",
                        ("description"): (
                            "Considered essentials, chosen for everyday life."
                        ),
                        "image_url": "/images/animorax-editorial-hero.webp",
                        "href": "#store-products",
                        "cta_label": "Shop the collection",
                    },
                ],
                "promotions": [
                    {
                        "title": "Discover the full collection",
                        "description": "Browse everything from our store",
                        ("image_url"): (
                            "/images/products/electronics-orbit-smart-watch.webp"
                        )
                        if electronic
                        else "/images/home/travel-backpack.jpg",
                        "href": "#store-products",
                        "cta_label": "View all products",
                    }
                ],
            }
            store.save(update_fields=("storefront", "updated_at"))
        self.stdout.write(
            self.style.SUCCESS(
                f"Reference catalogue ready: {len(ids)} selected products."
            )
        )
