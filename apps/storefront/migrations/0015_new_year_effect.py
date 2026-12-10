from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("storefront", "0014_gift_campaigns")]
    operations = [
        migrations.AddField(
            model_name="storefrontbranding",
            name="new_year_enabled",
            field=models.BooleanField(default=False),
        ),
    ]
