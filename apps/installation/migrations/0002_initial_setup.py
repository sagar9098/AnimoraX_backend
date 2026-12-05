from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.utils import timezone


def close_existing_installations(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    InitialSetup = apps.get_model("installation", "InitialSetup")
    database = schema_editor.connection.alias
    if User.objects.using(database).exists():
        owner = User.objects.using(database).filter(is_superuser=True).first()
        InitialSetup.objects.using(database).get_or_create(
            pk=1,
            defaults={
                "completed_at": timezone.now(),
                "administrator_id": owner.pk if owner else None,
                "configuration": {"existing_installation": True},
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("installation", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="InitialSetup",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("completed_at", models.DateTimeField()),
                ("configuration", models.JSONField(default=dict)),
                (
                    "administrator",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="initial_installations",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.RunPython(close_existing_installations, migrations.RunPython.noop),
    ]
