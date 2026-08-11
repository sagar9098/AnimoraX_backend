from django.db import migrations


def seed_default_homepage(apps, schema_editor):
    HomepageSection = apps.get_model("storefront", "HomepageSection")
    defaults = [
        {
            "section_type": "hero_slider",
            "title": "Everything you need, from sellers you can trust.",
            "subtitle": (
                "Discover configurable products, serviceable delivery options, "
                "and totals verified by AnimoraX."
            ),
            "layout": "editorial",
            "configuration": {
                "seed_key": "default-hero",
                "eyebrow": "Dynamic multi-vendor commerce",
                "primary_cta_label": "Explore products",
                "primary_cta_href": "/shop",
                "secondary_cta_label": "Create account",
                "secondary_cta_href": "/register",
                "items": [
                    {"title": "Backend-owned totals"},
                    {"title": "Live inventory validation"},
                    {"title": "Automatic carrier fallback"},
                ],
            },
            "sort_order": 10,
        },
        {
            "section_type": "custom",
            "title": "Clear decisions at every step.",
            "subtitle": "Built around certainty",
            "layout": "feature_grid",
            "configuration": {
                "seed_key": "default-features",
                "items": [
                    {
                        "title": "Dynamic discovery",
                        "body": (
                            "Categories, attributes, filters, variants, prices, "
                            "and stock come directly from marketplace APIs."
                        ),
                    },
                    {
                        "title": "Resilient delivery",
                        "body": (
                            "Configured carrier priorities continue to a healthy "
                            "fallback when the default cannot serve an address."
                        ),
                    },
                    {
                        "title": "Safe checkout",
                        "body": (
                            "Quotes, discounts, tax, shipping, reservations, "
                            "payments, and order snapshots stay backend authoritative."
                        ),
                    },
                ],
            },
            "sort_order": 20,
        },
    ]
    for values in defaults:
        seed_key = values["configuration"]["seed_key"]
        HomepageSection.objects.update_or_create(
            configuration__seed_key=seed_key,
            defaults=values,
        )


def remove_default_homepage(apps, schema_editor):
    HomepageSection = apps.get_model("storefront", "HomepageSection")
    HomepageSection.objects.filter(
        configuration__seed_key__in=("default-hero", "default-features")
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("storefront", "0001_initial")]

    operations = [migrations.RunPython(seed_default_homepage, remove_default_homepage)]
