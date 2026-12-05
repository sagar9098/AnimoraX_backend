"""One-time first-owner setup, closed by database state after initialization."""
from contextlib import contextmanager
import hashlib

from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, models, transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import APIException, NotFound, ValidationError

from apps.accounts.models import SellerProfile, User
from apps.common.db_locks import advisory_lock
from .models import InitialSetup


class SetupConflict(APIException):
    status_code = 409
    default_detail = "Installation is unavailable or another setup is in progress."
    default_code = "installation_unavailable"


def database_closed():
    tables = connection.introspection.table_names()
    if InitialSetup._meta.db_table in tables and InitialSetup.objects.exists():
        return True
    return User._meta.db_table in tables and User.objects.exists()


def available():
    try:
        return not database_closed()
    except DatabaseError:
        return False


def require_open():
    if not available():
        raise NotFound("The installer is closed. Existing stores cannot be reinstalled.")


@contextmanager
def exclusive_setup():
    # Connection-owned locks span web workers and are released on disconnect.
    name = "first-install:" + hashlib.sha256(connection.settings_dict["NAME"].encode()).hexdigest()[:40]
    with advisory_lock(name) as acquired:
        if not acquired:
            raise SetupConflict()
        yield


def configuration_schema():
    from apps.marketplace.models import BusinessSettings
    from apps.payments.models import PaymentProvider
    from apps.shipping.providers.registry import registry
    from apps.storefront.currency import STORE_CURRENCIES
    from apps.storefront.locales import SUPPORTED_LOCALES
    from apps.themes.builtins import BUILTIN_THEMES
    from .bootstrap_serializers import BUSINESS_FIELDS, COUNTRIES, INTEGRATION_FLAGS, InitialBusinessSerializer

    serializer = InitialBusinessSerializer()
    fields = []
    for name in BUSINESS_FIELDS:
        model_field = BusinessSettings._meta.get_field(name)
        field = serializer.fields[name]
        default = model_field.get_default()
        # Fresh stores start with an available method; external gateways are configured after setup.
        if name == "online_payment_enabled":
            default = False
        fields.append({"key": name, "label": name.replace("_", " ").capitalize(), "type": "checkbox" if isinstance(model_field, models.BooleanField) else "number", "default": default if isinstance(default, bool) else str(default), "minimum": str(field.min_value) if getattr(field, "min_value", None) is not None else None, "maximum": str(field.max_value) if getattr(field, "max_value", None) is not None else None, "step": "0.01" if isinstance(model_field, models.DecimalField) else "1"})
    return {"business": fields, "integrations": [{"key": key, "label": key.replace("_enabled", "").replace("_", " ").capitalize()} for key in INTEGRATION_FLAGS], "themes": [{"value": theme["slug"], "label": theme["name"]} for theme in BUILTIN_THEMES], "currencies": list(STORE_CURRENCIES), "locales": list(SUPPORTED_LOCALES), "countries": sorted(COUNTRIES), "payment_gateways": [{"value": key, "label": label} for key, label in PaymentProvider.Adapter.choices if key not in {"manual", "wallet", "internal_cash"}], "shipping_carriers": [{"value": key, "label": key.replace("_", " ").title()} for key in registry._adapters]}


def complete_setup(values):
    from apps.catalogue.models import TaxCategory
    from apps.inventory.models import Warehouse
    from apps.marketplace.models import BusinessSettings, StoreSettings
    from apps.storefront.models import StorefrontBranding, StorefrontLanguageSettings
    from apps.themes.models import ThemeVersion
    from apps.themes.services import publish_theme, seed_builtin_themes
    from .bootstrap_serializers import InitialBusinessSerializer

    with exclusive_setup():
        require_open()
        administrator = values["administrator"]
        store = values["store"]
        tasks = [{"label": "Activate your purchase", "path": "/admin/licence"}]
        if values["payment_gateways"]:
            tasks.append({"label": "Configure selected payment gateway accounts and webhooks", "path": "/admin/payments"})
        if store["shipping_mode"] == "later" or set(values["shipping_carriers"]) - {"manual"}:
            tasks.append({"label": "Configure shipping accounts, zones and rates", "path": "/admin/shipping"})
        if values["storage_preference"] != "local":
            tasks.append({"label": "Verify and select cloud storage", "path": "/admin/storage"})
        if values["requested_integrations"]:
            tasks.append({"label": "Configure external integration credentials before enabling them", "path": "/admin/marketplace"})
        with transaction.atomic():
            if database_closed():
                raise NotFound("The installer is closed.")
            owner = User.objects.create_superuser(
                email=administrator["email"], password=administrator["password"],
                first_name=administrator["first_name"], last_name=administrator["last_name"],
                mobile_number=administrator.get("mobile_number") or None,
            )
            owner.groups.add(Group.objects.get_or_create(name="admin")[0], Group.objects.get_or_create(name="seller")[0])
            slug = slugify(store["name"], allow_unicode=False)[:160] or "store"
            SellerProfile.objects.create(user=owner, store_name=store["name"], store_slug=slug, legal_name=store["legal_name"], tax_identifier=store["tax_identifier"], support_email=store["email"], support_mobile=store["phone"], kyc_status="approved", reviewed_by=owner, reviewed_at=timezone.now())
            StoreSettings.objects.create(seller=owner)
            Warehouse.objects.create(seller=owner, name="Main warehouse", code="main", address_line_1=store["address_line_1"], city=store["city"], state=store["state"], postal_code=store["postal_code"], country_code=store["country_code"], is_default=True)
            if store["shipping_mode"] != "later":
                from apps.shipping.models import ShippingProvider, ShippingProviderRule, ShippingServiceArea
                from apps.shipping.commerce_models import ShippingMethod, ShippingRate, ShippingZone
                provider, _ = ShippingProvider.objects.get_or_create(code="initial-manual", defaults={"name": "Manual delivery", "adapter_code": "manual", "is_active": True, "supports_cod": values["business"]["cod_enabled"], "health_status": "healthy"})
                ShippingServiceArea.objects.get_or_create(provider=provider, country_code=store["country_code"], defaults={"supports_cod": values["business"]["cod_enabled"]})
                ShippingProviderRule.objects.create(provider=provider, scope="seller", seller=owner, is_default=True)
                zone = ShippingZone.objects.create(seller=owner, name="Domestic delivery", countries=[store["country_code"]])
                method = ShippingMethod.objects.create(seller=owner, zone=zone, provider=provider, name="Standard delivery" if store["shipping_mode"] == "flat" else "Free delivery", kind=store["shipping_mode"], currency=store["currency"])
                if store["shipping_mode"] == "flat":
                    ShippingRate.objects.create(method=method, amount=store["shipping_charge"])
            config, _ = BusinessSettings.objects.get_or_create(pk=1)
            config.business_model = store["business_model"]
            config.inhouse_seller = owner
            config.company_name = store["legal_name"]
            config.company_email = store["email"]
            config.company_phone = store["phone"]
            config.company_address = ", ".join(store[key] for key in ("address_line_1", "city", "state", "postal_code", "country_code"))
            config.footer_tax_notice = store["footer_tax_notice"]
            tax_category, _ = TaxCategory.objects.get_or_create(code="standard", defaults={"name": "Standard tax", "rate": store["default_tax_rate"]})
            config.tax_calculation_mode = store["tax_mode"]
            config.order_tax_category = tax_category if store["tax_mode"] == "order" else None
            business = InitialBusinessSerializer(config, data=values["business"], partial=True)
            business.is_valid(raise_exception=True)
            business.save()
            branding, _ = StorefrontBranding.objects.get_or_create(pk=1)
            branding.name, branding.currency = store["name"], store["currency"]
            branding.seo_title = store["name"]
            branding.save()
            language, _ = StorefrontLanguageSettings.objects.get_or_create(pk=1)
            language.enabled_locales = list(dict.fromkeys(store["locales"]))
            language.save()
            seed_builtin_themes()
            version = ThemeVersion.objects.filter(theme__slug=values["theme"]).order_by("-number").first()
            if not version:
                raise ValidationError({"theme": "The selected theme could not be initialized."})
            publish_theme(version=version, scope="global", actor=owner)
            # These seed commands create provider definitions, never activate unconfigured accounts.
            from django.core.management import call_command
            from io import StringIO
            for command in ("seed_payment_gateways", "seed_shipping_providers"):
                call_command(command, stdout=StringIO())
            receipt = {"store_name": store["name"], "payment_gateways": values["payment_gateways"], "shipping_carriers": values["shipping_carriers"], "storage_preference": values["storage_preference"], "requested_integrations": values["requested_integrations"], "next_steps": tasks}
            InitialSetup.objects.create(pk=1, completed_at=timezone.now(), administrator=owner, configuration=receipt)
        return {"completed": True, "login_url": "/login?next=/admin/licence", "next_steps": tasks}
