from .models import StorefrontBranding

STORE_CURRENCIES = (
    "INR",
    "USD",
    "EUR",
    "GBP",
    "CAD",
    "AUD",
    "NZD",
    "SGD",
    "AED",
    "NGN",
    "GHS",
    "KES",
    "ZAR",
    "BRL",
    "MXN",
    "ARS",
    "CLP",
    "COP",
    "PEN",
    "UYU",
    "UGX",
    "TZS",
    "RWF",
    "XAF",
    "XOF",
    "MWK",
    "ZMW",
)


def get_store_currency():
    return (
        StorefrontBranding.objects.filter(pk=1)
        .values_list("currency", flat=True)
        .first()
        or "INR"
    )
