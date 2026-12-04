from django.urls import path

from .admin_dashboard import (
    AdminDashboardView,
    AdminOrderDetailView,
    AdminOrderListView,
)
from .database_views import (
    DatabaseDownloadView,
    DatabaseExportView,
    DatabaseRestoreView,
    DatabaseStatusView,
    DatabaseVerifyView,
)
from .storage_views import AdminStorageView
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
    path("admin/database/", DatabaseStatusView.as_view(), name="admin-database"),
    path(
        "admin/database/export/",
        DatabaseExportView.as_view(),
        name="admin-database-export",
    ),
    path(
        "admin/database/verify/",
        DatabaseVerifyView.as_view(),
        name="admin-database-verify",
    ),
    path(
        "admin/database/restore/",
        DatabaseRestoreView.as_view(),
        name="admin-database-restore",
    ),
    path(
        "admin/database/<uuid:archive_id>/download/",
        DatabaseDownloadView.as_view(),
        name="admin-database-download",
    ),
    path("admin/storage/", AdminStorageView.as_view(), name="admin-storage"),
    path("admin/dashboard/", AdminDashboardView.as_view(), name="admin-dashboard"),
    path("admin/orders/", AdminOrderListView.as_view(), name="admin-orders"),
    path(
        "admin/orders/<uuid:pk>/",
        AdminOrderDetailView.as_view(),
        name="admin-order-detail",
    ),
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
