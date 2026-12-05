from django.urls import path

from .bootstrap_views import SetupCompleteView, SetupConfigurationView, SetupStatusView

urlpatterns = [
    path("status/", SetupStatusView.as_view(), name="initial-setup-status"),
    path(
        "configuration/",
        SetupConfigurationView.as_view(),
        name="initial-setup-configuration",
    ),
    path("complete/", SetupCompleteView.as_view(), name="initial-setup-complete"),
]
