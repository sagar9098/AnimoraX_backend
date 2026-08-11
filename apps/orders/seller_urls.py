from rest_framework.routers import DefaultRouter

from .views import SellerOrderViewSet

app_name = "seller-orders"

router = DefaultRouter()
router.register("orders", SellerOrderViewSet, basename="order")

urlpatterns = router.urls
