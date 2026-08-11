from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import PaymentConfigurationView, PaymentViewSet, PaymentWebhookView

app_name = "payments"

router = DefaultRouter()
router.register("", PaymentViewSet, basename="payment")

urlpatterns = [
    path(
        "configuration/",
        PaymentConfigurationView.as_view(),
        name="configuration",
    ),
    path(
        "webhooks/<slug:provider_code>/",
        PaymentWebhookView.as_view(),
        name="webhook",
    ),
    *router.urls,
]
