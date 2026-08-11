from rest_framework.routers import DefaultRouter

from .admin_views import AdminHomepageSectionViewSet

app_name = "storefront-admin"

router = DefaultRouter()
router.register(
    "homepage-sections",
    AdminHomepageSectionViewSet,
    basename="homepage-section",
)

urlpatterns = router.urls
