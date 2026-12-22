from django.db import migrations


def seed_orbit_desk(apps, schema_editor):
    from apps.themes.builtins import BUILTIN_THEMES

    Theme = apps.get_model("themes", "Theme")
    ThemeVersion = apps.get_model("themes", "ThemeVersion")
    definition = next(item for item in BUILTIN_THEMES if item["slug"] == "orbit-desk")
    theme, _ = Theme.objects.using(schema_editor.connection.alias).get_or_create(
        slug="orbit-desk",
        defaults={
            **{
                key: definition[key]
                for key in (
                    "name",
                    "description",
                    "supports_dark_mode",
                    "accessibility_status",
                    "performance_level",
                    "motion_profile",
                )
            },
            "is_builtin": True,
            "is_enabled": True,
        },
    )
    ThemeVersion.objects.using(schema_editor.connection.alias).get_or_create(
        theme_id=theme.pk,
        number=1,
        defaults={
            "state": "published",
            **{
                key: definition[key]
                for key in (
                    "tokens",
                    "component_styles",
                    "composition_rules",
                    "fallback_tokens",
                )
            },
        },
    )


class Migration(migrations.Migration):
    dependencies = [("themes", "0006_seed_admin_hub")]
    operations = [migrations.RunPython(seed_orbit_desk, migrations.RunPython.noop)]

