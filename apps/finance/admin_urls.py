from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AdminCommissionRuleViewSet,
    AdminLedgerViewSet,
    AdminReportView,
    AdminSettlementViewSet,
)

app_name = "finance-admin"

router = DefaultRouter()
router.register(
    "commission-rules", AdminCommissionRuleViewSet, basename="commission-rule"
)
router.register("ledger", AdminLedgerViewSet, basename="ledger")
router.register("settlements", AdminSettlementViewSet, basename="settlement")

urlpatterns = [
    path("reports/<uuid:seller_id>/", AdminReportView.as_view(), name="report"),
    *router.urls,
]
