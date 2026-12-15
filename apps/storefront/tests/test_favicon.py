from io import BytesIO
from unittest.mock import patch

from PIL import Image
from rest_framework.test import APIRequestFactory

from apps.storefront.branding import BrandingFaviconView


def test_favicon_is_square_png_for_rectangular_logo():
    source = BytesIO()
    Image.new("RGB", (200, 50), "red").save(source, format="PNG")
    with patch("apps.storefront.branding.get_branding"), patch(
        "apps.storefront.branding.logo_bytes", return_value=source.getvalue()
    ):
        response = BrandingFaviconView().get(APIRequestFactory().get("/favicon/"))
    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert Image.open(BytesIO(response.content)).size == (96, 96)
