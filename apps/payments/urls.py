from django.urls import path
from rest_framework.routers import DefaultRouter

from .providers.launch import HostedLaunchView
from .regional_callbacks import RegionalCallbackView
from .views import PaymentConfigurationView, PaymentViewSet, PaymentWebhookView

app_name = "payments"

router = DefaultRouter()
router.register("", PaymentViewSet, basename="payment")

urlpatterns = [
    path("launch/", HostedLaunchView.as_view(), name="hosted-launch"),
    path(
        "callbacks/<slug:provider_code>/",
        RegionalCallbackView.as_view(),
        name="regional-callback",
    ),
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
