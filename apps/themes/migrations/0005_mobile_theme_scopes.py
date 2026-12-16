from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("themes", "0004_seed_modern_theme")]

    operations = [
        migrations.AlterField(
            model_name="themeassignment",
            name="scope",
            field=models.CharField(
                max_length=24,
                choices=[
                    ("global", "Global"),
                    ("customer_website", "Customer website"),
                    ("customer_app", "Customer mobile app"),
                    ("seller_app", "Seller mobile app"),
                    ("seller_storefront", "Seller storefront"),
                    ("admin_panel", "Admin panel"),
                    ("campaign", "Campaign"),
                    ("landing_page", "Landing page"),
                ],
            ),
        ),
    ]
