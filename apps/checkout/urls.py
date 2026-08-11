from rest_framework.routers import DefaultRouter

from .views import AddressViewSet, CheckoutQuoteViewSet

app_name = "checkout"

router = DefaultRouter()
router.register("addresses", AddressViewSet, basename="address")
router.register("quotes", CheckoutQuoteViewSet, basename="quote")

urlpatterns = router.urls
