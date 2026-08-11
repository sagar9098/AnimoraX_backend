from rest_framework.routers import DefaultRouter

from .views import SellerReturnViewSet

app_name = "seller-returns"

router = DefaultRouter()
router.register("returns", SellerReturnViewSet, basename="return")

urlpatterns = router.urls
