from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import AdminPaymentProviderViewSet, AdminRefundView

app_name = "admin-payments"

router = DefaultRouter()
router.register(
    "providers",
    AdminPaymentProviderViewSet,
    basename="provider",
)

urlpatterns = [
    path("refunds/", AdminRefundView.as_view(), name="refund"),
    *router.urls,
]
