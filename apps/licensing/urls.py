from django.urls import path

from .views import (
    ActivateLicenseView,
    DeactivateLicenseView,
    ReleaseCheckView,
    ReleaseDownloadView,
    TransferLicenseView,
    ValidateLicenseView,
)

app_name = "licensing"

urlpatterns = [
    path("activate/", ActivateLicenseView.as_view(), name="activate"),
    path("validate/", ValidateLicenseView.as_view(), name="validate"),
    path(
        "deactivate/",
        DeactivateLicenseView.as_view(),
        name="deactivate",
    ),
    path("transfer/", TransferLicenseView.as_view(), name="transfer"),
    path("releases/check/", ReleaseCheckView.as_view(), name="release-check"),
    path(
        "releases/download/<path:signed>/",
        ReleaseDownloadView.as_view(),
        name="release-download",
    ),
]
