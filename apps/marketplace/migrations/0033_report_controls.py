import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0032_bulk_catalogue_control")]
    operations = [
        migrations.AddField(
            model_name="businesssettings",
            name="reports_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="businesssettings",
            name="report_exports_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="businesssettings",
            name="report_row_limit",
            field=models.PositiveIntegerField(
                default=5000,
                validators=[
                    django.core.validators.MinValueValidator(100),
                    django.core.validators.MaxValueValidator(50000),
                ],
            ),
        ),
    ]
