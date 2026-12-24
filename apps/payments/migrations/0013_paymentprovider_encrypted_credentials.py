from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0012_expired_extra_charge_refunds")]

    operations = [
        migrations.AddField(
            model_name="paymentprovider",
            name="encrypted_credentials",
            field=models.BinaryField(default=bytes, editable=False),
        ),
    ]
