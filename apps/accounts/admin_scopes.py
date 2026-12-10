# Explicit route allowlist for delegated administrators. New API routes are
# unavailable to these accounts until assigned to a permission area here.
ADMIN_SCOPE_PATHS = {
    "marketplace": ("admin/marketplace/", "marketplace/choices/", "uploads/"),
    "dashboard": ("admin/dashboard/",),
    "orders": ("admin/orders/", "invoices/"),
    "products": ("admin/products/", "admin/product-audit-events/"),
    "catalogue": ("admin/catalogue/", "admin/search-synonyms/"),
    "payments": (
        "admin/payments/",
        "admin/marketplace/paid-revisions/",
        "admin/marketplace/order-reductions/",
    ),
    "finance": ("admin/finance/",),
    "shipping": ("admin/shipping/",),
    "operations": ("admin/shipping/", "admin/returns/", "admin/engagement/"),
    "appearance": ("admin/themes/",),
    "storefront": ("admin/storefront/", "uploads/"),
    "support": ("admin/engagement/support-tickets/",),
}

SELF_SERVICE_PATHS = {"auth/profile/", "auth/logout/", "auth/admin-password/"}
PUBLIC_READ_PREFIXES = (
    "catalogue/",
    "products/",
    "storefront/",
    "themes/",
    "marketplace/config/",
    "marketplace/choices/",
)


def delegated_request_allowed(request, scopes):
    path = request.path_info.removeprefix("/api/v1/")
    if path in SELF_SERVICE_PATHS:
        return True
    if request.method in {"GET", "HEAD", "OPTIONS"} and path.startswith(
        PUBLIC_READ_PREFIXES
    ):
        return True
    return any(
        path.startswith(prefix)
        for scope in scopes
        for prefix in ADMIN_SCOPE_PATHS.get(scope, ())
    )
