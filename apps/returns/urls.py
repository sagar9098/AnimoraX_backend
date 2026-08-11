from rest_framework.routers import DefaultRouter

from .views import CustomerReturnViewSet

app_name = "returns"

router = DefaultRouter()
router.register("", CustomerReturnViewSet, basename="return")

urlpatterns = router.urls
