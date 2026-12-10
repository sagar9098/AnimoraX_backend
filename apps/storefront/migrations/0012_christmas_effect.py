from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("storefront", "0011_sakura_rain")]
    operations = [
        migrations.AddField(
            model_name="storefrontbranding",
            name="christmas_enabled",
            field=models.BooleanField(default=False),
        ),
    ]
