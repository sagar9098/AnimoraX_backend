from django.urls import path

from .views import ThemeGalleryView, ThemeResolveView

app_name = "themes"

urlpatterns = [
    path("gallery/", ThemeGalleryView.as_view(), name="gallery"),
    path("resolve/", ThemeResolveView.as_view(), name="resolve"),
]
