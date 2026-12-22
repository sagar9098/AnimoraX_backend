from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("promotions", "0006_remaining_web_features")]
    operations = [
        migrations.AddField(
            model_name="coupon",
            name="product_scope",
            field=models.CharField(
                max_length=16,
                default="all",
                choices=[
                    ("all", "All eligible products"),
                    ("selected", "Selected products"),
                ],
            ),
        ),
        migrations.AddField(
            model_name="coupon",
            name="products",
            field=models.ManyToManyField(
                blank=True, related_name="coupons", to="products.product"
            ),
        ),
    ]
