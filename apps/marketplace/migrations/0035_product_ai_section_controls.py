import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0034_blog_and_image_analysis")]
    operations = [
        migrations.AddField(
            model_name="integrationsettings",
            name="ai_sections_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="integrationsettings",
            name="ai_section_daily_limit",
            field=models.PositiveIntegerField(
                default=50,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(10000),
                ],
            ),
        ),
    ]
