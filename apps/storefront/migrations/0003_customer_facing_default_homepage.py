from django.db import migrations

ORIGINAL_HERO_TITLE = "Everything you need, from sellers you can trust."
ORIGINAL_FEATURES_TITLE = "Clear decisions at every step."

HERO = {
    "title": "Everyday essentials, delivered to your door.",
    "subtitle": (
        "Shop electronics, fashion, beauty, home, and more from verified "
        "sellers across India."
    ),
    "configuration": {
        "seed_key": "default-hero",
        "eyebrow": "New this season",
        "primary_cta_label": "Shop now",
        "primary_cta_href": "/shop",
        "secondary_cta_label": "New arrivals",
        "secondary_cta_href": "/shop?ordering=-created_at",
        "items": [
            {"title": "Cash on delivery", "description": "Pay when it arrives."},
            {"title": "Easy returns", "description": "Start from your orders."},
            {"title": "Verified sellers", "description": "Every store is reviewed."},
        ],
    },
}

FEATURES = {
    "title": "Shopping made simple.",
    "subtitle": "Why AnimoraX",
    "configuration": {
        "seed_key": "default-features",
        "items": [
            {
                "title": "Tracked delivery",
                "body": "Follow every order from packing to your doorstep.",
            },
            {
                "title": "Secure payments",
                "body": "Pay online or choose cash on delivery at checkout.",
            },
            {
                "title": "Easy returns",
                "body": "Request a refund or replacement in a few taps.",
            },
        ],
    },
}


def refresh_copy(apps, schema_editor):
    HomepageSection = apps.get_model("storefront", "HomepageSection")
    for seed_key, original_title, values in (
        ("default-hero", ORIGINAL_HERO_TITLE, HERO),
        ("default-features", ORIGINAL_FEATURES_TITLE, FEATURES),
    ):
        # Only replace untouched seed content; keep anything an admin edited.
        HomepageSection.objects.filter(
            configuration__seed_key=seed_key,
            title=original_title,
        ).update(**values)


class Migration(migrations.Migration):
    dependencies = [("storefront", "0002_seed_default_homepage")]

    operations = [migrations.RunPython(refresh_copy, migrations.RunPython.noop)]
