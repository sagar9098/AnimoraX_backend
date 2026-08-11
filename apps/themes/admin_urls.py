from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AdminThemeAssignmentViewSet,
    AdminThemePreviewView,
    AdminThemePublicationViewSet,
    AdminThemeTokenOverrideViewSet,
    AdminThemeVersionViewSet,
    AdminThemeViewSet,
)

app_name = "themes-admin"

router = DefaultRouter()
router.register("gallery", AdminThemeViewSet, basename="theme")
router.register("versions", AdminThemeVersionViewSet, basename="version")
router.register(
    "token-overrides",
    AdminThemeTokenOverrideViewSet,
    basename="token-override",
)
router.register("assignments", AdminThemeAssignmentViewSet, basename="assignment")
router.register("publications", AdminThemePublicationViewSet, basename="publication")

urlpatterns = [
    path(
        "previews/<uuid:preview_id>/",
        AdminThemePreviewView.as_view(),
        name="preview",
    ),
    *router.urls,
]
