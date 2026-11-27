"""Local migration: preserve primary keys and verify every serialized object.

Run from backend with MySQL DB_* variables set. The SQLite source is opened
read-only; the target must contain only migration-generated reference data.
"""

# Django initializes before importing the application registry.
# ruff: noqa: E402
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
import django

django.setup()

from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.db import connections, transaction

source_path = Path(settings.BASE_DIR) / "db.sqlite3"
assert connections["default"].vendor == "mysql", "Target must be MySQL"
assert connections["default"].settings_dict["NAME"] == "animorax"
backup = source_path.with_name(
    f"db.sqlite3.before-mysql-{datetime.now():%Y%m%d-%H%M%S}.bak"
)
with (
    sqlite3.connect(f"file:{source_path}?mode=ro", uri=True) as source,
    sqlite3.connect(backup) as target,
):
    source.backup(target)
print("SQLite backup:", backup.name)
source_config = connections["default"].settings_dict.copy()
source_config.update(
    ENGINE="django.db.backends.sqlite3",
    NAME=f"file:{source_path}?mode=ro",
    OPTIONS={"uri": True},
    CONN_MAX_AGE=0,
)
connections.databases["source_sqlite"] = source_config
models = list(apps.get_models(include_auto_created=False))
allowed = {
    "contenttypes.ContentType",
    "auth.Permission",
    "auth.Group",
    "storefront.HomepageSection",
    "engagement.NotificationTemplate",
    "themes.Theme",
    "themes.ThemeVersion",
}
for model in models:
    if "--verify-only" not in sys.argv and model._meta.label not in allowed:
        assert model._base_manager.using("default").count() == 0, (
            f"Target contains {model._meta.label}; refusing overwrite"
        )


def exported(model, alias):
    rows = json.loads(
        serializers.serialize("json", model._base_manager.using(alias).order_by("pk"))
    )
    for row in rows:
        for key, value in row["fields"].items():
            if isinstance(value, str) and "T" in value and value.endswith("Z"):
                try:
                    row["fields"][key] = datetime.fromisoformat(
                        value.replace("Z", "+00:00")
                    ).isoformat()
                except ValueError:
                    pass
            elif isinstance(value, list) and model._meta.get_field(key).many_to_many:
                row["fields"][key] = sorted(value, key=str)
    return rows


payload = []
for model in models:
    payload.extend(exported(model, "source_sqlite"))
assert all(
    row["fields"]["combination_key"].isascii()
    for row in payload
    if row["model"] == "products.productvariant"
)
# Signals must treat this as fixture restoration, not create side effects.
with transaction.atomic(), connections["default"].constraint_checks_disabled():
    cursor = connections["default"].cursor()
    quote_name = connections["default"].ops.quote_name
    for model in (
        []
        if "--verify-only" in sys.argv
        else apps.get_models(include_auto_created=True)
    ):
        if model._meta.managed and not model._meta.proxy:
            cursor.execute(f"DELETE FROM {quote_name(model._meta.db_table)}")
    for obj in serializers.deserialize(
        "json",
        json.dumps([] if "--verify-only" in sys.argv else payload),
        using="default",
    ):
        obj.save(using="default")
    connections["default"].check_constraints()

for model in models:
    original = exported(model, "source_sqlite")
    restored = exported(model, "default")
    assert original == restored, f"Verification failed: {model._meta.label}"
print(
    "Verified",
    len(payload),
    "objects across",
    len(models),
    "models, including password hashes and private label bytes.",
)
print("Target MySQL database:", connections["default"].settings_dict["NAME"])
