from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("storefront", "0012_christmas_effect")]
    operations = [
        migrations.AddField(
            model_name="storefrontbranding",
            name="effect_settings",
            field=models.JSONField(default=dict, blank=True),
        )
    ]
