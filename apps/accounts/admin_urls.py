from django.urls import path
from rest_framework.routers import DefaultRouter

from .admin_access import DelegatedAdminView
from .deletion import AdminCustomerArchiveView
from .admin_views import AdminSellerProfileViewSet, AdminUserViewSet

app_name = "accounts-admin"

router = DefaultRouter()
router.register("users", AdminUserViewSet, basename="user")
router.register(
    "seller-profiles",
    AdminSellerProfileViewSet,
    basename="seller-profile",
)

urlpatterns = [
    path(
        "users/<uuid:pk>/archive/",
        AdminCustomerArchiveView.as_view(),
        name="customer-archive",
    ),
    path("delegated-admins/", DelegatedAdminView.as_view(), name="delegated-admins"),
    path(
        "delegated-admins/<uuid:pk>/",
        DelegatedAdminView.as_view(),
        name="delegated-admin",
    ),
    *router.urls,
]
