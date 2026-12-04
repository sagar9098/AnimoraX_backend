from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0042_storefront_composition")]

    operations = [
        migrations.AddField(
            model_name="businesssettings",
            name="footer_tax_notice_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="businesssettings",
            name="footer_tax_notice",
            field=models.CharField(blank=True, max_length=300),
        ),
    ]
