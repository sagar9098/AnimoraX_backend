from rest_framework.routers import DefaultRouter

from .views import (
    AdminProductAuditViewSet,
    AdminProductReviewViewSet,
    AdminSearchSynonymViewSet,
)

app_name = "product-admin"

router = DefaultRouter()
router.register("products", AdminProductReviewViewSet, basename="product")
router.register(
    "product-audit-events",
    AdminProductAuditViewSet,
    basename="audit-event",
)
router.register(
    "search-synonyms",
    AdminSearchSynonymViewSet,
    basename="search-synonym",
)

urlpatterns = router.urls
