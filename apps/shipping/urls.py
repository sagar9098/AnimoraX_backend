from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import CustomerShipmentViewSet, ShippingQuoteView, ShippingWebhookView

app_name = "shipping"

router = DefaultRouter()
router.register("shipments", CustomerShipmentViewSet, basename="shipment")

urlpatterns = [
    path("quote/", ShippingQuoteView.as_view(), name="quote"),
    path(
        "webhooks/<slug:provider_code>/",
        ShippingWebhookView.as_view(),
        name="webhook",
    ),
    *router.urls,
]
