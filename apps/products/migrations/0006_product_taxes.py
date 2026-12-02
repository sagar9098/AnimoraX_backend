from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0005_product_youtube_video_id"),
        ("marketplace", "0030_extra_charge_capture_timestamp"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="taxes",
            field=models.ManyToManyField(
                blank=True, related_name="assigned_products", to="marketplace.namedtax"
            ),
        ),
    ]
