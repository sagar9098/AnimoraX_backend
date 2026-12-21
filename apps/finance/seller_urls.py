from django.urls import path
from rest_framework.routers import DefaultRouter

from .seller_analytics import SellerAnalyticsView
from .views import SellerLedgerViewSet, SellerReportView, SellerSettlementViewSet

app_name = "seller-finance"

router = DefaultRouter()
router.register("finance/ledger", SellerLedgerViewSet, basename="ledger")
router.register("finance/settlements", SellerSettlementViewSet, basename="settlement")

urlpatterns = [
    path("analytics/", SellerAnalyticsView.as_view(), name="analytics"),
    path(
        "analytics/products/<uuid:product_id>/",
        SellerAnalyticsView.as_view(),
        name="product-analytics",
    ),
    path("finance/report/", SellerReportView.as_view(), name="report"),
    *router.urls,
]
