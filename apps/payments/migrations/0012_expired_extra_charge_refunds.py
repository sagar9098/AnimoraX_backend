import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0011_standalone_order_extra_charges"),
        ("marketplace", "0036_order_edit_and_recovery_controls"),
    ]
    operations = [
        migrations.AddField(
            model_name="refund",
            name="recovery_extra_charge",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="recovery_refund",
                to="marketplace.orderextracharge",
            ),
        )
    ]
