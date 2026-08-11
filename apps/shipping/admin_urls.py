from rest_framework.routers import DefaultRouter

from .views import (
    AdminShipmentViewSet,
    ShippingProviderAttemptViewSet,
    ShippingProviderRuleViewSet,
    ShippingProviderViewSet,
    ShippingServiceAreaViewSet,
)

app_name = "shipping-admin"

router = DefaultRouter()
router.register("providers", ShippingProviderViewSet, basename="provider")
router.register(
    "provider-rules",
    ShippingProviderRuleViewSet,
    basename="provider-rule",
)
router.register("shipments", AdminShipmentViewSet, basename="shipment")
router.register(
    "service-areas",
    ShippingServiceAreaViewSet,
    basename="service-area",
)
router.register(
    "attempts",
    ShippingProviderAttemptViewSet,
    basename="attempt",
)

urlpatterns = router.urls
