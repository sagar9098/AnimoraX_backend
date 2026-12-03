from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("storefront", "0009_commerce_homepage")]
    operations = [
        migrations.AddField(
            model_name="storefrontbranding",
            name="cdn_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="storefrontbranding",
            name="cdn_base_url",
            field=models.URLField(blank=True, max_length=500),
        ),
    ]
