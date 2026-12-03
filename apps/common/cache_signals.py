import logging

from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save

from .api_cache import invalidate

log = logging.getLogger(__name__)
PUBLIC_APPS = {
    "catalogue",
    "products",
    "inventory",
    "promotions",
    "storefront",
    "themes",
}
PUBLIC_MARKETPLACE = {
    "businesssettings",
    "storesettings",
    "storefollow",
    "contentpage",
    "pageseo",
    "currencyrate",
    "analyticsintegration",
    "errorroute",
    "producttranslation",
    "contenttranslation",
    "blogcategory",
}
REPORT_APPS = {"orders", "billing", "finance", "inventory", "returns", "payments"}


def changed(sender, **kwargs):
    if kwargs.get("raw") or kwargs.get("action", "post_add") not in {
        "post_add",
        "post_remove",
        "post_clear",
    }:
        return
    app, model = sender._meta.app_label, sender._meta.model_name
    families = set()
    if (
        app in PUBLIC_APPS
        or app == "marketplace"
        and model in PUBLIC_MARKETPLACE
        or app == "accounts"
        and model in {"user", "sellerprofile"}
    ):
        families.add("public")
    if app in REPORT_APPS or app == "marketplace" and model == "commerceexpense":
        families.add("reports")
    for family in families:

        def refresh(chosen=family):
            try:
                invalidate(chosen)
            except Exception:
                # A committed business transaction must not be reported as failed
                # merely because its cache invalidation transport was unavailable.
                log.error("API cache invalidation unavailable for %s", chosen)

        transaction.on_commit(refresh)


def connect():
    post_save.connect(changed, dispatch_uid="api-cache-save", weak=False)
    post_delete.connect(changed, dispatch_uid="api-cache-delete", weak=False)
    m2m_changed.connect(changed, dispatch_uid="api-cache-m2m", weak=False)
