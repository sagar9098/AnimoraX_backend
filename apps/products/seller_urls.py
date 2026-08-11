from rest_framework.routers import DefaultRouter

from .views import (
    SellerProductImageViewSet,
    SellerProductSpecificationViewSet,
    SellerProductVariantViewSet,
    SellerProductViewSet,
)

app_name = "seller-products"

router = DefaultRouter()
router.register("products", SellerProductViewSet, basename="product")
router.register(
    "product-images",
    SellerProductImageViewSet,
    basename="product-image",
)
router.register(
    "product-specifications",
    SellerProductSpecificationViewSet,
    basename="product-specification",
)
router.register(
    "product-variants",
    SellerProductVariantViewSet,
    basename="product-variant",
)

urlpatterns = router.urls
