from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("returns", "0003_reversepickup_account")]
    operations = [
        migrations.AddField(
            model_name="reversepickup",
            name="provider_snapshot",
            field=models.JSONField(default=dict, blank=True),
        )
    ]
