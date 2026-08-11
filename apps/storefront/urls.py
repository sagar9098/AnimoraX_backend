from rest_framework.routers import DefaultRouter

from .views import (
    HomepageSectionViewSet,
    RecentlyViewedViewSet,
    WishlistItemViewSet,
)

app_name = "storefront"

router = DefaultRouter()
router.register(
    "homepage-sections",
    HomepageSectionViewSet,
    basename="homepage-section",
)
router.register(
    "wishlist-items",
    WishlistItemViewSet,
    basename="wishlist-item",
)
router.register(
    "recently-viewed",
    RecentlyViewedViewSet,
    basename="recently-viewed",
)

urlpatterns = router.urls
