from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .preferences import NotificationPreferencesView
from .product_analytics import ProductAnalyticsEventView
from .views import (
    CustomerProductReviewViewSet,
    CustomerSellerReviewViewSet,
    CustomerSupportTicketViewSet,
    NotificationViewSet,
    PublicProductReviewViewSet,
    PublicSellerReviewViewSet,
)

app_name = "engagement"

public = DefaultRouter()
public.register(
    "product-reviews", PublicProductReviewViewSet, basename="product-review"
)
public.register("seller-reviews", PublicSellerReviewViewSet, basename="seller-review")

mine = DefaultRouter()
mine.register(
    "product-reviews", CustomerProductReviewViewSet, basename="my-product-review"
)
mine.register(
    "seller-reviews", CustomerSellerReviewViewSet, basename="my-seller-review"
)

notifications = DefaultRouter()
notifications.register("", NotificationViewSet, basename="notification")

support = DefaultRouter()
support.register("tickets", CustomerSupportTicketViewSet, basename="ticket")

urlpatterns = [
    path("product-analytics-events/", ProductAnalyticsEventView.as_view()),
    path("notification-preferences/", NotificationPreferencesView.as_view()),
    *public.urls,
    path("mine/", include(mine.urls)),
    path("notifications/", include(notifications.urls)),
    path("support/", include(support.urls)),
]
