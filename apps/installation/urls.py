from django.urls import path

from .views import (
    LicenceActivateView,
    LicenceDeactivateView,
    LicenceRefreshView,
    LicenceUpdateLinkView,
    LicenceView,
    SetupSummaryView,
    LicencePlatformsView,
)

app_name = "installation"

urlpatterns = [
    path("platforms/", LicencePlatformsView.as_view(), name="platforms"),
    path("setup-summary/", SetupSummaryView.as_view(), name="setup-summary"),
    path("", LicenceView.as_view(), name="licence"),
    path("activate/", LicenceActivateView.as_view(), name="activate"),
    path("refresh/", LicenceRefreshView.as_view(), name="refresh"),
    path("deactivate/", LicenceDeactivateView.as_view(), name="deactivate"),
    path("update-link/", LicenceUpdateLinkView.as_view(), name="update-link"),
]
