from django.urls import include, path

from .admin_access import AdminPasswordView
from .browser_refresh import BrowserRefreshView
from .deletion import AccountDeletionView
from .views import (
    AdminWorkspaceView,
    LoginView,
    LogoutView,
    PasswordResetView,
    ProfileView,
    RefreshTokenView,
    RegistrationView,
    SellerKycSubmitView,
    SellerProfileView,
)

app_name = "accounts"

urlpatterns = [
    path("browser-refresh/", BrowserRefreshView.as_view(), name="browser-refresh"),
    path("delete-account/", AccountDeletionView.as_view(), name="delete-account"),
    path("otp/", include("apps.accounts.otp.urls")),
    path("register/", RegistrationView.as_view(), name="register"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("password-reset/", PasswordResetView.as_view(), name="password-reset"),
    path("profile/", ProfileView.as_view(), name="profile"),
    path("admin-password/", AdminPasswordView.as_view(), name="admin-password"),
    path("admin-workspace/", AdminWorkspaceView.as_view(), name="admin-workspace"),
    path("seller-profile/", SellerProfileView.as_view(), name="seller-profile"),
    path(
        "seller-profile/submit-kyc/",
        SellerKycSubmitView.as_view(),
        name="seller-submit-kyc",
    ),
    path("token/", LoginView.as_view(), name="token-obtain"),
    path("token/refresh/", RefreshTokenView.as_view(), name="token-refresh"),
]
