from ..models import OTPProvider, OTPProviderRule


def select_otp_providers(country_code):
    normalized_country = country_code.upper()
    country_rules = (
        OTPProviderRule.objects.select_related("provider")
        .filter(
            country_code__iexact=normalized_country,
            is_active=True,
            provider__is_active=True,
        )
        .order_by(
            "-is_default",
            "priority",
            "provider__priority",
            "created_at",
        )
    )
    selected_providers = [rule.provider for rule in country_rules]
    selected_provider_ids = {provider.id for provider in selected_providers}

    global_providers = OTPProvider.objects.filter(is_active=True).order_by(
        "-is_default",
        "priority",
        "created_at",
    )

    selected_providers.extend(
        provider
        for provider in global_providers
        if provider.id not in selected_provider_ids
        and (
            not provider.country_codes
            or normalized_country
            in {country.upper() for country in provider.country_codes}
        )
    )
    return selected_providers
