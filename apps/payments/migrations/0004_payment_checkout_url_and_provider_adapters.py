from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0003_paymenttransaction_cancel_choice"),
    ]

    operations = [
        migrations.AlterField(
            model_name="paymentprovider",
            name="adapter_code",
            field=models.CharField(
                choices=[
                    ("manual", "Manual"),
                    ("razorpay", "Razorpay"),
                    ("stripe", "Stripe"),
                    ("paypal", "PayPal"),
                    ("phonepe", "PhonePe"),
                ],
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="payment",
            name="checkout_url",
            field=models.URLField(blank=True, max_length=2048),
        ),
    ]
