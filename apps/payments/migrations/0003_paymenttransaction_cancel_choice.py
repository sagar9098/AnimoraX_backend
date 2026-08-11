from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0002_payment_payment_provider_order_uniq_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="paymenttransaction",
            name="transaction_type",
            field=models.CharField(
                choices=[
                    ("create", "Create"),
                    ("verify", "Verify"),
                    ("webhook", "Webhook"),
                    ("failure", "Failure"),
                    ("retry", "Retry"),
                    ("cancel", "Cancel"),
                    ("refund", "Refund"),
                ],
                max_length=16,
            ),
        ),
    ]
