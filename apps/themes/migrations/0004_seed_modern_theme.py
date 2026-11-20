from django.db import migrations


def seed_modern(apps, schema_editor):
    from apps.themes.builtins import BUILTIN_THEMES

    Theme = apps.get_model("themes", "Theme")
    ThemeVersion = apps.get_model("themes", "ThemeVersion")
    definition = next(item for item in BUILTIN_THEMES if item["slug"] == "modern")
    theme, _ = Theme.objects.update_or_create(
        slug="modern",
        defaults={
            "name": definition["name"],
            "description": definition["description"],
            "is_builtin": True,
            "is_enabled": True,
            "supports_dark_mode": definition["supports_dark_mode"],
            "accessibility_status": definition["accessibility_status"],
            "performance_level": definition["performance_level"],
            "motion_profile": definition["motion_profile"],
        },
    )
    ThemeVersion.objects.update_or_create(
        theme=theme,
        number=1,
        defaults={
            "state": "published",
            "tokens": definition["tokens"],
            "component_styles": definition["component_styles"],
            "composition_rules": definition["composition_rules"],
            "fallback_tokens": definition["fallback_tokens"],
        },
    )


class Migration(migrations.Migration):
    dependencies = [("themes", "0003_alter_themetokenoverride_token")]

    operations = [migrations.RunPython(seed_modern, migrations.RunPython.noop)]
