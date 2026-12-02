from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0031_product_and_order_tax_policy")]
    operations = [
        migrations.AddField(
            model_name="businesssettings",
            name="bulk_catalogue_enabled",
            field=models.BooleanField(default=True),
        )
    ]
