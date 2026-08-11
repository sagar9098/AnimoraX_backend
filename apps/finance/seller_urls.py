from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import SellerLedgerViewSet, SellerReportView, SellerSettlementViewSet

app_name = "seller-finance"

router = DefaultRouter()
router.register("finance/ledger", SellerLedgerViewSet, basename="ledger")
router.register("finance/settlements", SellerSettlementViewSet, basename="settlement")

urlpatterns = [
    path("finance/report/", SellerReportView.as_view(), name="report"),
    *router.urls,
]
