from rest_framework.routers import DefaultRouter

from .views import AdminReturnViewSet

app_name = "returns-admin"

router = DefaultRouter()
router.register("requests", AdminReturnViewSet, basename="return")

urlpatterns = router.urls
