from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

CHANNELS = [
    ("in_app", "In app"),
    ("email", "Email"),
    ("sms", "SMS"),
    ("push", "Push"),
    ("whatsapp", "WhatsApp"),
]
STATUSES = [
    ("pending", "Pending"),
    ("processing", "Processing"),
    ("sent", "Sent"),
    ("failed", "Failed"),
    ("skipped", "Skipped"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("engagement", "0006_remaining_web_features"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="NotificationPreference",
            fields=[
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        serialize=False,
                        related_name="notification_preference",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                ("channels", models.JSONField(default=dict)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.AddField(
            model_name="notificationtemplate",
            name="preference_category",
            field=models.CharField(
                max_length=24,
                default="auto",
                choices=[
                    ("auto", "Automatic"),
                    ("orders", "My orders"),
                    ("price_drop", "Price drops"),
                    ("back_in_stock", "Back in stock"),
                    ("recommendations", "Recommendations"),
                    ("reviews", "Feedback and reviews"),
                    ("support", "Support updates"),
                    ("general", "Other updates"),
                ],
            ),
        ),
        migrations.AlterField(
            model_name="notificationtemplate",
            name="channel",
            field=models.CharField(max_length=16, choices=CHANNELS),
        ),
        migrations.AlterField(
            model_name="notification",
            name="channel",
            field=models.CharField(max_length=16, choices=CHANNELS),
        ),
        migrations.AlterField(
            model_name="notification",
            name="status",
            field=models.CharField(max_length=16, choices=STATUSES, default="pending"),
        ),
        migrations.AlterField(
            model_name="notificationattempt",
            name="status",
            field=models.CharField(max_length=16, choices=STATUSES),
        ),
    ]
