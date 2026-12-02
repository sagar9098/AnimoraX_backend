import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("marketplace", "0030_extra_charge_capture_timestamp"),
        ("products", "0006_product_taxes"),
        ("catalogue", "0003_taxcategory_hsn_code_taxrule"),
    ]

    operations = [
        migrations.AddField(
            model_name="businesssettings",
            name="tax_calculation_mode",
            field=models.CharField(
                choices=[
                    ("category", "Category taxes"),
                    ("product", "Product taxes"),
                    ("order", "Order-wide taxes"),
                ],
                default="category",
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="businesssettings",
            name="order_tax_category",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="order_tax_policies",
                to="catalogue.taxcategory",
            ),
        ),
    ]
