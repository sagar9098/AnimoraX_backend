from .models import StorefrontBranding

STORE_CURRENCIES = ("INR", "USD", "EUR", "GBP", "CAD", "AUD", "NZD", "SGD", "AED")


def get_store_currency():
    return (
        StorefrontBranding.objects.filter(pk=1)
        .values_list("currency", flat=True)
        .first()
        or "INR"
    )
