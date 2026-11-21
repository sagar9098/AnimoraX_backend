from django.db import migrations

LINK = "{% if order_url %}\n\nView your order: {{ order_url }}{% endif %}"
TEMPLATES = {
    "order-placed": (
        "Order {{ order_number }} confirmed",
        "Hi {{ customer_name }}, thanks for your order! We have received order "
        "{{ order_number }} ({{ currency }} {{ order_total }}) and the seller is "
        "preparing it. We will let you know when it ships." + LINK,
    ),
    "order-shipped": (
        "Your package from order {{ order_number }} has shipped",
        "Good news, {{ customer_name }}! Package {{ package_number }} from order "
        "{{ order_number }} is on its way. You can follow it under My orders." + LINK,
    ),
    "order-out-for-delivery": (
        "Out for delivery today: order {{ order_number }}",
        "{{ customer_name }}, package {{ package_number }} from order "
        "{{ order_number }} is out for delivery and should reach you today." + LINK,
    ),
    "order-delivered": (
        "Order {{ order_number }} delivered",
        "Your order {{ order_number }} has been delivered. We hope you love it, "
        "{{ customer_name }}! You can review your purchase or start a return from "
        "My orders." + LINK,
    ),
    "order-cancelled": (
        "Order {{ order_number }} cancelled",
        "Hi {{ customer_name }}, order {{ order_number }} has been cancelled. If you "
        "paid online, any refund will be sent to your original payment method." + LINK,
    ),
    "seller-new-order": (
        "New order {{ package_number }}",
        "Hi {{ seller_name }}, you have a new order {{ package_number }} "
        "({{ currency }} {{ package_total }}). Pack it from your seller dashboard "
        "under Orders.",
    ),
}


def seed(apps, schema_editor):
    NotificationTemplate = apps.get_model("engagement", "NotificationTemplate")
    for code, (subject, body) in TEMPLATES.items():
        for channel in ("in_app", "email"):
            # Never overwrite a template an admin has already customised.
            NotificationTemplate.objects.get_or_create(
                code=code,
                channel=channel,
                defaults={"subject_template": subject, "body_template": body},
            )


def unseed(apps, schema_editor):
    NotificationTemplate = apps.get_model("engagement", "NotificationTemplate")
    NotificationTemplate.objects.filter(code__in=TEMPLATES).delete()


class Migration(migrations.Migration):
    dependencies = [("engagement", "0003_media_assets")]

    operations = [migrations.RunPython(seed, unseed)]
