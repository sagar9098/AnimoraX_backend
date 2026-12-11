from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory
from rest_framework.views import APIView

from apps.common.media import public_image_download_asset
from apps.common.request_policy import TokenBucketMiddleware
from apps.common.views import MediaDownloadView

PATH = "/api/v1/uploads/00000000-0000-0000-0000-000000000001/download/"


def test_public_image_bypasses_shared_bucket(settings):
    settings.API_TOKEN_BUCKET_ENABLED = True
    response = HttpResponse("image")
    with (
        patch("apps.common.media.public_image_download_asset", return_value=object()),
        patch(
            "apps.common.request_policy.client_identity",
            side_effect=AssertionError("budget consumed"),
        ),
    ):
        assert (
            TokenBucketMiddleware(lambda request: response)(RequestFactory().get(PATH))
            is response
        )


def test_only_public_images_bypass_endpoint_throttles():
    view = MediaDownloadView()
    view.request = RequestFactory().get(PATH)
    with patch("apps.common.views.public_image_download_asset", return_value=object()):
        assert view.get_throttles() == []
    with (
        patch("apps.common.views.public_image_download_asset", return_value=None),
        patch.object(APIView, "get_throttles", return_value=["private-throttle"]),
    ):
        assert view.get_throttles() == ["private-throttle"]


def test_image_requires_clean_image_purpose_and_anonymous_permission():
    request = RequestFactory().get(PATH)
    with (
        patch("apps.common.media.MediaAsset.objects.filter") as query,
        patch("apps.common.media.can_access_media", return_value=False) as permission,
    ):
        assert public_image_download_asset(request) is None
        filters = query.call_args.kwargs
        assert filters["status"] == "clean"
        assert "digital_product" not in filters["purpose__in"]
        assert "support_attachment" not in filters["purpose__in"]
        assert "image/webp" in filters["content_type__in"]
        assert permission.call_args.args[0].is_anonymous


def test_unrelated_routes_never_resolve_an_asset():
    with patch("apps.common.media.MediaAsset.objects.filter") as query:
        assert (
            public_image_download_asset(RequestFactory().get("/api/v1/products/"))
            is None
        )
        assert public_image_download_asset(RequestFactory().post(PATH)) is None
        query.assert_not_called()
