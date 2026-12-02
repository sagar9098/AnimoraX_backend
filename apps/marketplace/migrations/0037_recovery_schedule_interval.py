import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0036_order_edit_and_recovery_controls")]
    operations = [
        migrations.AddField(
            model_name="businesssettings",
            name="order_recovery_interval_seconds",
            field=models.PositiveIntegerField(
                default=60,
                validators=[
                    django.core.validators.MinValueValidator(30),
                    django.core.validators.MaxValueValidator(3600),
                ],
            ),
        ),
        migrations.AddField(
            model_name="businesssettings",
            name="order_recovery_last_run_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
