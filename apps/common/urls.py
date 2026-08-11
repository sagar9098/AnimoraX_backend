from django.urls import path

from .views import (
    HealthCheckView,
    MediaAssetDetailView,
    MediaCompleteView,
    MediaContentView,
    MediaDownloadView,
    MediaIntentView,
    ReadinessCheckView,
)

app_name = "common"

urlpatterns = [
    path("health/", HealthCheckView.as_view(), name="health"),
    path("health/ready/", ReadinessCheckView.as_view(), name="readiness"),
    path("uploads/", MediaIntentView.as_view(), name="media-intent"),
    path(
        "uploads/<uuid:asset_id>/",
        MediaAssetDetailView.as_view(),
        name="media-detail",
    ),
    path(
        "uploads/<uuid:asset_id>/content/",
        MediaContentView.as_view(),
        name="media-content",
    ),
    path(
        "uploads/<uuid:asset_id>/complete/",
        MediaCompleteView.as_view(),
        name="media-complete",
    ),
    path(
        "uploads/<uuid:asset_id>/download/",
        MediaDownloadView.as_view(),
        name="media-download",
    ),
]
