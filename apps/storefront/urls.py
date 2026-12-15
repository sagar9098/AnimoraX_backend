from django.urls import path
from rest_framework.routers import DefaultRouter

from .branding import BrandingFaviconView, BrandingLogoView, PublicBrandingView
from .campaigns import PublicGiftCampaignViewSet
from .language_views import PublicLanguageSettingsView
from .views import (
    HomepageSectionViewSet,
    RecentlyViewedViewSet,
    WishlistItemViewSet,
)

app_name = "storefront"

router = DefaultRouter()
router.register("campaigns", PublicGiftCampaignViewSet, basename="public-campaign")
router.register(
    "homepage-sections",
    HomepageSectionViewSet,
    basename="homepage-section",
)
router.register(
    "wishlist-items",
    WishlistItemViewSet,
    basename="wishlist-item",
)
router.register(
    "recently-viewed",
    RecentlyViewedViewSet,
    basename="recently-viewed",
)

urlpatterns = [
    path("branding/", PublicBrandingView.as_view(), name="branding"),
    path("branding/favicon/", BrandingFaviconView.as_view(), name="branding-favicon"),
    path("branding/logo/", BrandingLogoView.as_view(), name="branding-logo"),
    path("languages/", PublicLanguageSettingsView.as_view(), name="languages"),
    *router.urls,
]
