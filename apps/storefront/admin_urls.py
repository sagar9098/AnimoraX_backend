from django.urls import path
from rest_framework.routers import DefaultRouter

from .admin_views import AdminHomepageSectionViewSet
from .branding import AdminBrandingView
from .campaigns import AdminGiftCampaignViewSet
from .language_views import AdminLanguageSettingsView

app_name = "storefront-admin"

router = DefaultRouter()
router.register("gift-campaigns", AdminGiftCampaignViewSet, basename="gift-campaign")
router.register(
    "homepage-sections",
    AdminHomepageSectionViewSet,
    basename="homepage-section",
)

urlpatterns = [
    path("branding/", AdminBrandingView.as_view(), name="branding"),
    path("languages/", AdminLanguageSettingsView.as_view(), name="languages"),
    *router.urls,
]
