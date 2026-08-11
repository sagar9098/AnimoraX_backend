from rest_framework.routers import DefaultRouter

from .views import (
    AdminLicenseActivationViewSet,
    AdminLicenseAuditViewSet,
    AdminLicenseProductViewSet,
    AdminLicenseReleaseViewSet,
)

app_name = "licensing-admin"

router = DefaultRouter()
router.register("products", AdminLicenseProductViewSet, basename="product")
router.register("releases", AdminLicenseReleaseViewSet, basename="release")
router.register("activations", AdminLicenseActivationViewSet, basename="activation")
router.register("audit", AdminLicenseAuditViewSet, basename="audit")

urlpatterns = router.urls
