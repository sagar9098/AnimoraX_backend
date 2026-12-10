from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("storefront", "0010_public_asset_cdn")]
    operations = [
        migrations.AddField(
            model_name="storefrontbranding",
            name="sakura_rain_enabled",
            field=models.BooleanField(default=False),
        ),
    ]
