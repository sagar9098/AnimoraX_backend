import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0033_report_controls")]
    operations = [
        migrations.AddField(
            model_name="integrationsettings",
            name="ai_blog_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="ai_vision_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="ai_blog_daily_limit",
            field=models.PositiveIntegerField(
                default=50,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(10000),
                ],
            ),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="ai_vision_daily_limit",
            field=models.PositiveIntegerField(
                default=20,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(1000),
                ],
            ),
        ),
    ]
