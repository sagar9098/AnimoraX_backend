import copy

from apps.shipping.models import ShippingAccount
from apps.shipping.providers.base import ShippingProviderError


def bind_account(provider, seller_id, account=None):
    """Resolve credentials on Django only; never mutate the global provider."""
    accounts = ShippingAccount.objects.filter(provider=provider)
    selected = account or accounts.filter(seller_id=seller_id).first()
    if selected:
        if (
            selected.seller_id != seller_id
            or selected.provider_id != provider.id
            or not selected.is_active
        ):
            raise ShippingProviderError("shipping_account_unavailable")
        provider = copy.copy(provider)
        provider.encrypted_credentials = selected.encrypted_credentials
        provider.credential_env_var = selected.credential_env_var
        provider.webhook_secret_env_var = selected.webhook_secret_env_var
        provider.shipping_account = selected
    elif accounts.exists():
        # A store-specific integration must never borrow another store's account.
        raise ShippingProviderError("shipping_account_unavailable")
    return provider
