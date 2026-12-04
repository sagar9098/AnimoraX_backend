from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.installation.views import PublicLicenceStateView

urlpatterns = [
    path("api/v1/install/", include("apps.installation.bootstrap_urls")),
    path("admin/", admin.site.urls),
    path("api/v1/", include("apps.common.urls")),
    path("api/v1/", include("apps.marketplace.urls")),
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/catalogue/", include("apps.catalogue.urls")),
    path(
        "api/v1/admin/catalogue/",
        include("apps.catalogue.admin_urls"),
    ),
    path("api/v1/products/", include("apps.products.urls")),
    path("api/v1/seller/", include("apps.products.seller_urls")),
    path("api/v1/seller/", include("apps.inventory.urls")),
    path("api/v1/storefront/", include("apps.storefront.urls")),
    path("api/v1/admin/storefront/", include("apps.storefront.admin_urls")),
    path("api/v1/cart/", include("apps.carts.urls")),
    path("api/v1/shipping/", include("apps.shipping.urls")),
    path("api/v1/admin/shipping/", include("apps.shipping.admin_urls")),
    path("api/v1/checkout/", include("apps.checkout.urls")),
    path("api/v1/orders/", include("apps.orders.urls")),
    path("api/v1/invoices/", include("apps.billing.urls")),
    path("api/v1/payments/", include("apps.payments.urls")),
    path("api/v1/admin/payments/", include("apps.payments.admin_urls")),
    path("api/v1/returns/", include("apps.returns.urls")),
    path("api/v1/seller/", include("apps.returns.seller_urls")),
    path("api/v1/admin/returns/", include("apps.returns.admin_urls")),
    path("api/v1/engagement/", include("apps.engagement.urls")),
    path("api/v1/admin/engagement/", include("apps.engagement.admin_urls")),
    path("api/v1/seller/", include("apps.finance.seller_urls")),
    path("api/v1/admin/finance/", include("apps.finance.admin_urls")),
    path("api/v1/themes/", include("apps.themes.urls")),
    path("api/v1/admin/themes/", include("apps.themes.admin_urls")),
    path("api/v1/seller/", include("apps.orders.seller_urls")),
    path("api/v1/seller/", include("apps.shipping.seller_urls")),
    path("api/v1/admin/", include("apps.products.admin_urls")),
    path("api/v1/admin/", include("apps.accounts.admin_urls")),
    path("api/v1/admin/licence/", include("apps.installation.urls")),
    path(
        "api/v1/licence-state/",
        PublicLicenceStateView.as_view(),
        name="licence-state",
    ),
    path("api/v1/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path(
        "api/v1/docs/",
        SpectacularSwaggerView.as_view(url_name="api-schema"),
        name="api-docs",
    ),
]

if settings.LICENSE_SERVER_ROLE == "author":
    urlpatterns += [
        path("api/v1/licences/", include("apps.licensing.urls")),
        path("api/v1/admin/licensing/", include("apps.licensing.admin_urls")),
    ]
