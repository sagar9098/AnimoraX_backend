from rest_framework.routers import DefaultRouter

from .views import SellerShipmentViewSet

app_name = "seller-shipments"

router = DefaultRouter()
router.register("shipments", SellerShipmentViewSet, basename="shipment")

urlpatterns = router.urls
