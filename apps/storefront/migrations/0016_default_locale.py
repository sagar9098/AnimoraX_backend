from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("storefront", "0015_new_year_effect")]
    operations = [
        migrations.AddField(
            model_name="storefrontlanguagesettings",
            name="default_locale",
            field=models.CharField(max_length=16, default="en"),
        )
    ]
