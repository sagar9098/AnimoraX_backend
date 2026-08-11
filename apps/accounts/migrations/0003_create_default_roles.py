from django.db import migrations


def create_default_roles(apps, schema_editor):
    group_model = apps.get_model("auth", "Group")
    role_names = (
        "customer",
        "seller",
        "admin",
        "support_agent",
        "delivery_partner",
    )

    for role_name in role_names:
        group_model.objects.get_or_create(name=role_name)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_alter_user_mobile_number_and_more"),
    ]

    operations = [
        migrations.RunPython(
            create_default_roles,
            migrations.RunPython.noop,
        ),
    ]
