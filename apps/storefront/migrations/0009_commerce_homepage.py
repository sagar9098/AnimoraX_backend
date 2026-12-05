"""Move the existing demo homepage into an editable commerce composition."""

from django.db import migrations


def compose_home(apps, schema_editor):
    Section = apps.get_model("storefront", "HomepageSection")
    Category = apps.get_model("catalogue", "Category")
    Product = apps.get_model("products", "Product")
    db = schema_editor.connection.alias

    def change(key, **values):
        section = Section.objects.using(db).filter(configuration__seed_key=key).first()
        if section:
            config = values.pop("configuration", section.configuration)
            section.configuration = {**config, "seed_key": key}
            for field, value in values.items():
                setattr(section, field, value)
            section.save(using=db)
        else:
            config = values.pop("configuration", {})
            Section.objects.using(db).create(
                configuration={**config, "seed_key": key}, **values
            )

    change(
        "default-hero",
        section_type="hero_slider",
        title="Upgrade your everyday",
        subtitle="Thoughtful finds for your desk, wardrobe and home.",
        sort_order=10,
        item_limit=3,
        platform="all",
        layout="editorial",
        configuration={
            "autoplay": True,
            "slide_interval_seconds": 6,
            "slides": [
                {
                    "title": "Upgrade your everyday",
                    "eyebrow": "THE EVERYDAY EDIT",
                    "description": "Discover sound, style and essentials you'll reach for every day.",
                    "image_url": "/images/home/headphones.jpg",
                    "dark_image_url": "/images/home/headphones-dark.jpg",
                    "href": "/shop?category=electronics",
                    "cta_label": "Shop the tech edit",
                },
                {
                    "title": "Make room for good living",
                    "eyebrow": "AT HOME WITH ANIMORAX",
                    "description": "Small details. Softer spaces. Find your next favourite for home.",
                    "image_url": "/images/home/living-room.jpg",
                    "href": "/shop?category=home",
                    "cta_label": "Explore home",
                },
                {
                    "title": "Your next everyday favourite",
                    "eyebrow": "THE STYLE EDIT",
                    "description": "Fresh layers and easy accessories, ready for wherever the day takes you.",
                    "image_url": "/images/animorax-editorial-hero.webp",
                    "href": "/shop?category=fashion",
                    "cta_label": "Discover the collection",
                },
            ],
            "items": [],
        },
    )
    change(
        "demo-categories",
        section_type="category_grid",
        title="Shop by category",
        sort_order=20,
        item_limit=6,
        platform="all",
        layout="compact",
        configuration={},
    )
    change(
        "reference-top-deals",
        section_type="product_grid",
        title="Top deals",
        subtitle="Everyday favourites, better prices",
        sort_order=30,
        item_limit=5,
        platform="all",
        layout="grid",
        content_source={"ordering": "-created_at"},
        configuration={},
    )
    change(
        "reference-promotions",
        section_type="advertisement",
        title="Explore the collections",
        sort_order=40,
        item_limit=2,
        platform="all",
        layout="promotions",
        configuration={
            "items": [
                {
                    "title": "Smart tech. Smarter days.",
                    "description": "Sound, wearables and desk essentials",
                    "image_url": "/images/products/electronics-orbit-smart-watch.webp",
                    "href": "/shop?category=electronics",
                    "cta_label": "Shop smart",
                },
                {
                    "title": "Modern home. Better living.",
                    "description": "Find a little more comfort",
                    "image_url": "/images/home/living-room.jpg",
                    "href": "/shop?category=home",
                    "cta_label": "Shop home",
                },
            ]
        },
    )
    categories = list(
        Category.objects.using(db).filter(is_active=True).values("slug", "name")
    )
    targets = [
        ("Headphones", "electronics", "electronics-pulse-wireless-headphones"),
        ("Watches", "electronics", "electronics-orbit-smart-watch"),
        ("Footwear", "fashion", "fashion-everyday-classic-sneakers"),
        ("Bags", "fashion", "fashion-canvas-weekender-bag"),
        ("Home details", "home", "home-textured-ceramic-vase"),
        ("Fitness", "sports", "sports-adjustable-dumbbell-set"),
    ]
    active_slugs = {item["slug"] for item in categories}
    cards = []
    for title, category, slug in targets:
        product = Product.objects.using(db).filter(slug=slug, status="approved").first()
        if product and category in active_slugs:
            cards.append(
                {
                    "title": title,
                    "image_url": f"/images/products/{slug}.webp",
                    "href": f"/shop/{product.pk}",
                }
            )
    change(
        "demo-brands",
        section_type="category_grid",
        title="Trending categories",
        sort_order=50,
        item_limit=6,
        platform="all",
        layout="grid",
        configuration={"items": cards},
    )
    for key, order, kind in [
        ("demo-new-arrivals", 60, "new_arrivals"),
        ("demo-electronics", 70, "product_carousel"),
        ("demo-home", 80, "product_grid"),
        ("demo-fitness", 90, "product_carousel"),
    ]:
        Section.objects.using(db).filter(configuration__seed_key=key).update(
            sort_order=order, item_limit=10, section_type=kind, platform="all"
        )
    change(
        "default-features",
        section_type="promotional_strip",
        title="Shop with confidence",
        sort_order=100,
        item_limit=4,
        platform="all",
        layout="editorial",
        configuration={
            "items": [
                {
                    "title": "Tracked delivery",
                    "description": "Follow your order's journey",
                },
                {"title": "Secure payments", "description": "Choose how you pay"},
                {"title": "Customer support", "description": "We're here to help"},
                {"title": "Easy returns", "description": "Start from your orders"},
            ]
        },
    )


class Migration(migrations.Migration):
    dependencies = [("storefront", "0008_editorial_activity")]
    operations = [migrations.RunPython(compose_home, migrations.RunPython.noop)]
