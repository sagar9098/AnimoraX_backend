from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0015_customer_account_archive")]

    operations = [
        migrations.AlterField(
            model_name="user",
            name="billing_tax_type",
            field=models.CharField(
                blank=True,
                choices=[("", "None"), ("gstin", "GSTIN"), ("vat", "VAT")],
                max_length=12,
            ),
        ),
    ]
