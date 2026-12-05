from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0041_edit_collection_refunded_status")]
    operations = [
        migrations.AddField(
            model_name="storesettings",
            name="storefront",
            field=models.JSONField(default=dict, blank=True),
        ),
        migrations.AddField(
            model_name="businesssettings",
            name="seller_storefront_enabled",
            field=models.BooleanField(default=True),
        ),
    ]
