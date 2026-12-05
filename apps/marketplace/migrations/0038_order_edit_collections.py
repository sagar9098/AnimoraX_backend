import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("marketplace", "0037_recovery_schedule_interval"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="businesssettings",
            name="order_edit_cod_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="businesssettings",
            name="order_edit_offline_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="OrderEditCollection",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        primary_key=True,
                        default=uuid.uuid4,
                        editable=False,
                        serialize=False,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "method",
                    models.CharField(
                        max_length=12,
                        choices=[
                            ("cod", "Cash on delivery"),
                            ("offline", "Offline payment"),
                        ],
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        max_length=16,
                        default="pending",
                        choices=[
                            ("pending", "Pending"),
                            ("collected", "Collected"),
                            ("refund_pending", "Refund reconciliation"),
                        ],
                    ),
                ),
                ("payment_details", models.JSONField(default=dict, blank=True)),
                ("method_snapshot", models.JSONField(default=dict, blank=True)),
                ("reference", models.CharField(max_length=128, blank=True)),
                ("collected_at", models.DateTimeField(null=True, blank=True)),
                (
                    "change",
                    models.OneToOneField(
                        to="marketplace.orderreduction",
                        related_name="collection",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
                (
                    "offline_method",
                    models.ForeignKey(
                        to="marketplace.offlinepaymentmethod",
                        on_delete=django.db.models.deletion.PROTECT,
                        null=True,
                        blank=True,
                    ),
                ),
                (
                    "collected_by",
                    models.ForeignKey(
                        to=settings.AUTH_USER_MODEL,
                        on_delete=django.db.models.deletion.PROTECT,
                        null=True,
                        blank=True,
                    ),
                ),
            ],
            options={"ordering": ("-created_at",)},
        ),
    ]
