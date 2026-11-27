"""Add a curated demo collection without changing existing catalogue records."""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from apps.inventory.models import Inventory
from apps.products.models import (
    Product,
    ProductImage,
    ProductVariant,
    ProductVariantAttribute,
)

COLLECTION = [
    (
        "Soft Knit Cardigan",
        "Sunday Soft Knit Cardigan",
        "2499",
        "A soft knit, a relaxed silhouette. Your everyday layering piece.",
    ),
    (
        "Relaxed Denim Jacket",
        "Off-Duty Denim Jacket",
        "3299",
        "Easy layers for late afternoons and weekend plans.",
    ),
    (
        "Everyday Classic Sneakers",
        "Daybreak Everyday Sneakers",
        "2999",
        "A versatile pair for the daily rotation, from coffee runs to city walks.",
    ),
    (
        "Canvas Weekender Bag",
        "The Weekend Carryall",
        "2799",
        "Room for a change of plans. A canvas carryall for short escapes.",
    ),
    (
        "Classic Aviator Sunglasses",
        "City Edit Aviator Sunglasses",
        "1999",
        "An enduring silhouette to finish your everyday look.",
    ),
    (
        "Essential Cotton Shirt",
        "The Everyday Cotton Shirt",
        "1799",
        "An easy cotton shirt for a considered, uncomplicated wardrobe.",
    ),
    (
        "Tailored Straight Trousers",
        "Studio Straight-Leg Trousers",
        "2199",
        "A straight-leg silhouette that moves from workdays to weekends.",
    ),
    (
        "Premium Everyday Tote",
        "The Daily Tote",
        "1799",
        "A simple carry-all for the things you take everywhere.",
    ),
]


class Command(BaseCommand):
    help = (
        "Add eight curated fashion demo products using matching local catalogue images."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        created = 0
        for index, (source_name, name, price, description) in enumerate(COLLECTION):
            slug = "style-edit-" + slugify(name)
            if Product.objects.filter(slug=slug).exists():
                continue
            source = Product.objects.filter(name=source_name, status="approved").first()
            if source is None:
                raise CommandError(f"Missing source product: {source_name}")
            product = Product.objects.create(
                seller=source.seller,
                category=source.category,
                brand=source.brand,
                base_unit=source.base_unit,
                name=name,
                slug=slug,
                short_description=description,
                description=description + " " + source.description,
                search_keywords="style edit fashion curated " + name.lower(),
                minimum_quantity=source.minimum_quantity,
                maximum_quantity=source.maximum_quantity,
                quantity_step=source.quantity_step,
                status="approved",
            )
            images = list(source.images.all())
            if not images:
                raise CommandError(f"Missing product image: {source_name}")
            for order, image in enumerate(images):
                ProductImage.objects.create(
                    product=product,
                    image_url=image.image_url,
                    alt_text=name,
                    is_primary=order == 0,
                    sort_order=order,
                )
            for order, variant in enumerate(source.variants.filter(is_active=True)):
                stock = variant.inventory_balances.filter(
                    warehouse__is_active=True
                ).first()
                if stock is None:
                    raise CommandError(f"Missing warehouse for {source_name}")
                new_variant = ProductVariant.objects.create(
                    product=product,
                    title=variant.title,
                    sku=f"STYLE-{index + 1:02d}-{order + 1:02d}",
                    combination_key=variant.combination_key,
                    selling_price=Decimal(price),
                    mrp=Decimal(price),
                    weight=variant.weight,
                    length=variant.length,
                    width=variant.width,
                    height=variant.height,
                    hs_code=variant.hs_code,
                    country_of_origin=variant.country_of_origin,
                    requires_shipping=variant.requires_shipping,
                    shipping_lead_days=variant.shipping_lead_days,
                    is_default=order == 0,
                    is_active=True,
                )
                for assignment in variant.attribute_assignments.all():
                    ProductVariantAttribute.objects.create(
                        variant=new_variant,
                        attribute=assignment.attribute,
                        attribute_value=assignment.attribute_value,
                    )
                Inventory.objects.create(
                    warehouse=stock.warehouse,
                    variant=new_variant,
                    on_hand_quantity=30,
                    reserved_quantity=0,
                )
            created += 1
        self.stdout.write(
            self.style.SUCCESS(
                f"Added {created} curated demo products; existing products unchanged."
            )
        )
