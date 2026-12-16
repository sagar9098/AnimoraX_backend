from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0013_browser_refresh_rotation")]
    operations = [
        migrations.AddField(
            model_name="user",
            name="billing_company_name",
            field=models.CharField(max_length=200, blank=True),
        ),
        migrations.AddField(
            model_name="user",
            name="billing_tax_country",
            field=models.CharField(max_length=2, default="IN", blank=True),
        ),
        migrations.AddField(
            model_name="user",
            name="billing_tax_type",
            field=models.CharField(
                max_length=12,
                blank=True,
                choices=[
                    ("", "None"),
                    ("gstin", "GSTIN"),
                    ("vat", "VAT"),
                    ("other", "Other tax ID"),
                ],
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="billing_tax_number",
            field=models.CharField(max_length=64, blank=True),
        ),
    ]
