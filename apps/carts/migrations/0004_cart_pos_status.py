from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("carts", "0003_remove_cart_cart_has_owner_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="cart",
            name="status",
            field=models.CharField(
                choices=[
                    ("active", "Active"),
                    ("pos", "Point of sale"),
                    ("merged", "Merged"),
                    ("converted", "Converted"),
                    ("abandoned", "Abandoned"),
                ],
                default="active",
                max_length=16,
            ),
        ),
    ]
