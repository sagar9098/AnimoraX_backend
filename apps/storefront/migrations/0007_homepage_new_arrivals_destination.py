from django.db import migrations


def use_homepage_product_anchor(apps, schema_editor):
    sections = apps.get_model("storefront", "HomepageSection")
    database = schema_editor.connection.alias
    for section in sections.objects.using(database).filter(
        section_type="hero_slider",
        configuration__seed_key="default-hero",
        configuration__secondary_cta_href="/shop?ordering=-created_at",
    ):
        section.configuration["secondary_cta_href"] = "#home-products"
        section.save(using=database, update_fields=("configuration",))

    from apps.storefront.cache import invalidate_homepage_cache

    invalidate_homepage_cache()


class Migration(migrations.Migration):
    dependencies = [("storefront", "0006_storefrontbranding_currency")]
    operations = [
        migrations.RunPython(use_homepage_product_anchor, migrations.RunPython.noop)
    ]
