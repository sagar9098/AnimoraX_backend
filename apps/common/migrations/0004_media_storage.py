import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


def preserve_existing_storage(apps, schema_editor):
    backend = getattr(settings, "MEDIA_STORAGE_BACKEND", "local")
    # Before this migration only these two backends existed.
    if backend not in {"local", "custom_http"}:
        backend = "local"
    apps.get_model("common", "MediaAsset").objects.update(storage_backend=backend)
    apps.get_model("common", "MediaStorageSettings").objects.get_or_create(
        pk=1, defaults={"default_backend": backend}
    )


class Migration(migrations.Migration):
    dependencies = [("common", "0003_api_rate_bucket")]
    operations = [
        migrations.CreateModel(
            name="MediaStorageAccount",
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
                ("provider", models.CharField(max_length=20)),
                ("location", models.CharField(max_length=64, unique=True)),
                ("options", models.JSONField(default=dict)),
                (
                    "encrypted_credentials",
                    models.BinaryField(default=bytes, editable=False),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name="MediaStorageSettings",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        primary_key=True, default=1, editable=False, serialize=False
                    ),
                ),
                (
                    "default_backend",
                    models.CharField(
                        max_length=20,
                        default="local",
                        choices=[
                            ("local", "Local"),
                            ("s3", "S3"),
                            ("cloudinary", "Cloudinary"),
                            ("custom_http", "Legacy HTTP gateway"),
                        ],
                    ),
                ),
                (
                    "default_account",
                    models.ForeignKey(
                        to="common.mediastorageaccount",
                        null=True,
                        blank=True,
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="MediaStorageTask",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        primary_key=True,
                        auto_created=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("operation", models.CharField(max_length=12)),
                ("payload", models.JSONField(default=dict)),
                (
                    "status",
                    models.CharField(max_length=12, default="pending", db_index=True),
                ),
                ("attempts", models.PositiveIntegerField(default=0)),
                (
                    "available_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.AddField(
            model_name="mediaasset",
            name="storage_backend",
            field=models.CharField(
                max_length=20,
                default="local",
                choices=[
                    ("local", "Local"),
                    ("s3", "S3"),
                    ("cloudinary", "Cloudinary"),
                    ("custom_http", "Legacy HTTP gateway"),
                ],
            ),
        ),
        migrations.AddField(
            model_name="mediaasset",
            name="storage_account",
            field=models.ForeignKey(
                to="common.mediastorageaccount",
                null=True,
                blank=True,
                on_delete=django.db.models.deletion.PROTECT,
            ),
        ),
        migrations.AddField(
            model_name="mediaasset",
            name="storage_metadata",
            field=models.JSONField(default=dict, blank=True),
        ),
        migrations.AddField(
            model_name="mediaasset",
            name="storage_revision",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(preserve_existing_storage, migrations.RunPython.noop),
    ]
