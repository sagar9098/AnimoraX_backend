import uuid

import django.db.models.functions.text
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("products", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="SearchQueryEvent",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("query", models.CharField(db_index=True, max_length=160)),
                ("results_count", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ("-created_at",)},
        ),
        migrations.CreateModel(
            name="SearchSynonym",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("phrase", models.CharField(max_length=120)),
                ("alternatives", models.JSONField(default=list)),
                ("is_active", models.BooleanField(default=True)),
            ],
            options={"ordering": ("phrase",)},
        ),
        migrations.AddIndex(
            model_name="searchqueryevent",
            index=models.Index(
                fields=["query", "created_at"],
                name="prod_search_query_time_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="searchsynonym",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("phrase"),
                name="prod_search_synonym_phrase_ci_uniq",
            ),
        ),
    ]
