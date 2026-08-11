from rest_framework.routers import DefaultRouter

from .views import PublicProductViewSet

app_name = "products"

router = DefaultRouter()
router.register("", PublicProductViewSet, basename="product")

urlpatterns = router.urls
