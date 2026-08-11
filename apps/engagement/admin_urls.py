from rest_framework.routers import DefaultRouter

from .views import (
    AdminNotificationTemplateViewSet,
    AdminProductReviewViewSet,
    AdminSellerReviewViewSet,
    AgentSupportTicketViewSet,
)

app_name = "engagement-admin"

router = DefaultRouter()
router.register("product-reviews", AdminProductReviewViewSet, basename="product-review")
router.register("seller-reviews", AdminSellerReviewViewSet, basename="seller-review")
router.register(
    "notification-templates",
    AdminNotificationTemplateViewSet,
    basename="notification-template",
)
router.register("support-tickets", AgentSupportTicketViewSet, basename="support-ticket")

urlpatterns = router.urls
