from django.db import migrations, models
from apps.marketplace.models import default_customer_tax_identifier_types


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0047_broadcast_queue_completed_at_and_more")]

    operations = [
        migrations.AddField(
            model_name="businesssettings",
            name="customer_tax_identifier_types",
            field=models.JSONField(
                blank=True,
                default=default_customer_tax_identifier_types,
                help_text="Enabled customer tax identifier types: gstin and/or vat.",
            ),
        ),
    ]
