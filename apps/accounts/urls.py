from django.urls import include, path

from .views import (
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
    path("otp/", include("apps.accounts.otp.urls")),
    path("register/", RegistrationView.as_view(), name="register"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("password-reset/", PasswordResetView.as_view(), name="password-reset"),
    path("profile/", ProfileView.as_view(), name="profile"),
    path("seller-profile/", SellerProfileView.as_view(), name="seller-profile"),
    path(
        "seller-profile/submit-kyc/",
        SellerKycSubmitView.as_view(),
        name="seller-submit-kyc",
    ),
    path("token/", LoginView.as_view(), name="token-obtain"),
    path("token/refresh/", RefreshTokenView.as_view(), name="token-refresh"),
]
