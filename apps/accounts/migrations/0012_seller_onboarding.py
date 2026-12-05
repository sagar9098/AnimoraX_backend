from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0011_account_deletion")]
    operations = [
        migrations.AddField(
            model_name="sellerprofile",
            name="onboarding_details",
            field=models.JSONField(default=dict, blank=True),
        ),
        migrations.AlterField(
            model_name="sellerprofile",
            name="tax_identifier",
            field=models.CharField(max_length=64, blank=True),
        ),
    ]
