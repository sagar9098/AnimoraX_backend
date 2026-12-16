from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("orders", "0006_staff_order_edit_fields")]
    operations = [
        migrations.AddField(
            model_name="order",
            name="booking_source",
            field=models.CharField(default="unknown", editable=False, max_length=16),
        ),
        migrations.AddField(
            model_name="order",
            name="client_details",
            field=models.JSONField(default=dict, editable=False),
        ),
    ]
