from rest_framework.routers import DefaultRouter

from .views import CustomerOrderViewSet

app_name = "orders"

router = DefaultRouter()
router.register("", CustomerOrderViewSet, basename="order")

urlpatterns = router.urls
