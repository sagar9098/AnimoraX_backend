import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("marketplace", "0035_product_ai_section_controls"),
        ("orders", "0006_staff_order_edit_fields"),
    ]
    operations = [
        *[
            migrations.AddField(
                model_name="businesssettings",
                name=name,
                field=models.BooleanField(default=True),
            )
            for name in (
                "order_editing_enabled",
                "seller_order_editing_enabled",
                "order_edit_address_enabled",
                "order_edit_prices_enabled",
                "order_edit_status_enabled",
                "extra_payment_recovery_enabled",
            )
        ],
        *[
            migrations.AddField(
                model_name="businesssettings",
                name=name,
                field=models.PositiveIntegerField(
                    default=30,
                    validators=[
                        django.core.validators.MinValueValidator(5),
                        django.core.validators.MaxValueValidator(10080),
                    ],
                ),
            )
            for name in (
                "extra_payment_timeout_minutes",
                "pending_order_timeout_minutes",
            )
        ],
        migrations.AddField(
            model_name="orderreduction",
            name="payment_deadline",
            field=models.DateTimeField(null=True, blank=True),
        ),
        migrations.AddField(
            model_name="orderreduction",
            name="stock_released_at",
            field=models.DateTimeField(null=True, blank=True),
        ),
        migrations.AlterField(
            model_name="orderreduction",
            name="status",
            field=models.CharField(
                max_length=20,
                default="requested",
                choices=[
                    ("requested", "Requested"),
                    ("refunding", "Refund in progress"),
                    ("awaiting_payment", "Awaiting additional gateway payment"),
                    ("expired", "Payment deadline expired"),
                    ("refund_pending", "Awaiting provider"),
                    ("manual_review", "Provider review required"),
                    ("completed", "Completed"),
                    ("rejected", "Rejected"),
                ],
            ),
        ),
        migrations.AlterField(
            model_name="orderextracharge",
            name="status",
            field=models.CharField(
                max_length=16,
                default="initializing",
                choices=[
                    ("initializing", "Initializing"),
                    ("created", "Created"),
                    ("captured", "Captured"),
                    ("unknown", "Needs provider review"),
                    ("expired", "Checkout expired"),
                ],
            ),
        ),
    ]
