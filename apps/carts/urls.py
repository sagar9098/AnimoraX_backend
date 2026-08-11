from django.urls import path

from .views import (
    CartCouponView,
    CartDetailView,
    CartItemCollectionView,
    CartItemDetailView,
    CartMergeView,
    CartSessionView,
)

app_name = "carts"

urlpatterns = [
    path("session/", CartSessionView.as_view(), name="session"),
    path("", CartDetailView.as_view(), name="detail"),
    path("items/", CartItemCollectionView.as_view(), name="items"),
    path(
        "items/<uuid:item_id>/",
        CartItemDetailView.as_view(),
        name="item-detail",
    ),
    path("coupon/", CartCouponView.as_view(), name="coupon"),
    path("merge/", CartMergeView.as_view(), name="merge"),
]
