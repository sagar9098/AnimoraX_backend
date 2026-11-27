from django.urls import path
from rest_framework.routers import DefaultRouter

from .commerce_api import (
    ShippingAccountViewSet,
    ShippingLabelDownload,
    ShippingMethodViewSet,
    ShippingRateViewSet,
    ShippingZoneViewSet,
    StoreProviderList,
)
from .views import CustomerShipmentViewSet, ShippingQuoteView, ShippingWebhookView

app_name = "shipping"

router = DefaultRouter()
router.register("shipments", CustomerShipmentViewSet, basename="shipment")
router.register("store/accounts", ShippingAccountViewSet, basename="store-account")
router.register("store/zones", ShippingZoneViewSet, basename="store-zone")
router.register("store/methods", ShippingMethodViewSet, basename="store-method")
router.register("store/rates", ShippingRateViewSet, basename="store-rate")

urlpatterns = [
    path("store/providers/", StoreProviderList.as_view(), name="store-providers"),
    path(
        "labels/<uuid:pk>/download.pdf/",
        ShippingLabelDownload.as_view(),
        name="label-download",
    ),
    path("quote/", ShippingQuoteView.as_view(), name="quote"),
    path(
        "webhooks/<slug:provider_code>/",
        ShippingWebhookView.as_view(),
        name="webhook",
    ),
    *router.urls,
]
