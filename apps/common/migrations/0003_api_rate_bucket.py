from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("common", "0002_alter_mediaasset_purpose")]

    operations = [
        migrations.CreateModel(
            name="ApiRateBucket",
            fields=[
                (
                    "key",
                    models.CharField(max_length=64, primary_key=True, serialize=False),
                ),
                ("tokens", models.FloatField()),
                ("updated_at", models.DateTimeField(db_index=True)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(tokens__gte=0), name="api_bucket_nonnegative"
                    )
                ]
            },
        )
    ]
