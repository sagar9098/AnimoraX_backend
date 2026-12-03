import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0012_seller_onboarding")]
    operations = [
        migrations.CreateModel(
            name="BrowserRefreshRotation",
            fields=[
                (
                    "jti",
                    models.CharField(max_length=255, primary_key=True, serialize=False),
                ),
                ("binding_hash", models.CharField(max_length=64)),
                ("encrypted_tokens", models.BinaryField()),
                ("expires_at", models.DateTimeField(db_index=True)),
                (
                    "user",
                    models.ForeignKey(
                        to=settings.AUTH_USER_MODEL,
                        on_delete=django.db.models.deletion.CASCADE,
                    ),
                ),
            ],
        )
    ]
