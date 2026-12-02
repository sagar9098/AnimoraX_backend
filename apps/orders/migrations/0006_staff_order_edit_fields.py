from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("orders", "0005_paid_revision_reconciliation")]
    operations = [
        migrations.AddField(
            model_name="order",
            name="stock_expired_at",
            field=models.DateTimeField(null=True, blank=True),
        ),
        migrations.AddField(
            model_name="sellerorder",
            name="address_snapshot",
            field=models.JSONField(default=dict, blank=True),
        ),
        migrations.AddField(
            model_name="sellerorder",
            name="billing_address_snapshot",
            field=models.JSONField(default=dict, blank=True),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="is_removed",
            field=models.BooleanField(default=False),
        ),
    ]
