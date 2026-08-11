from rest_framework.routers import DefaultRouter

from .admin_views import AdminSellerProfileViewSet, AdminUserViewSet

app_name = "accounts-admin"

router = DefaultRouter()
router.register("users", AdminUserViewSet, basename="user")
router.register(
    "seller-profiles",
    AdminSellerProfileViewSet,
    basename="seller-profile",
)

urlpatterns = router.urls
