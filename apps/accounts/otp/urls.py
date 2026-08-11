from django.urls import path

from .views import OTPSendView, OTPVerifyView

app_name = "otp"

urlpatterns = [
    path("send/", OTPSendView.as_view(), name="send"),
    path("verify/", OTPVerifyView.as_view(), name="verify"),
]
