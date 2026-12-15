import hashlib
from io import BytesIO

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.settings import api_settings

from apps.accounts.permissions import IsAdmin
from apps.common import api_serializers as serializers
from apps.common.api_cache import cached_read
from apps.common.parsers import StrictJSONParser as JSONParser

from .currency import STORE_CURRENCIES
from .effects import (
    EffectSettingsSerializer,
    merge_effect_settings,
    publish_effect_artwork,
)
from .models import StorefrontBranding


def get_branding():
    return StorefrontBranding.objects.filter(pk=1).first() or StorefrontBranding()


def brand_name(branding):
    return branding.name or settings.INVOICE_MARKETPLACE_NAME


def logo_bytes(branding):
    if branding.logo:
        return bytes(branding.logo)
    name = brand_name(branding)
    initials = (
        "AX"
        if name == "AnimoraX"
        else "".join(word[0] for word in name.split()[:2]).upper()
    )
    image = Image.new("RGB", (192, 192), "#a5b4fc")
    draw = ImageDraw.Draw(image)
    draw.text(
        (96, 96),
        initials,
        fill="#111118",
        font=ImageFont.load_default(size=68),
        anchor="mm",
    )
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class BrandingSerializer(serializers.Serializer):
    sakura_rain_enabled = serializers.BooleanField(required=False)
    christmas_enabled = serializers.BooleanField(required=False)
    new_year_enabled = serializers.BooleanField(required=False)
    effect_settings = EffectSettingsSerializer(required=False)
    cdn_enabled = serializers.BooleanField(required=False)
    cdn_base_url = serializers.URLField(
        max_length=500, allow_blank=True, required=False
    )
    currency = serializers.ChoiceField(choices=STORE_CURRENCIES)
    name = serializers.CharField(max_length=100, allow_blank=True)
    seo_title = serializers.CharField(max_length=120, allow_blank=True)
    seo_description = serializers.CharField(max_length=320, allow_blank=True)
    logo = serializers.FileField(write_only=True)
    reset_logo = serializers.BooleanField(write_only=True)

    def validate_cdn_base_url(self, value):
        if value:
            from urllib.parse import urlsplit

            from apps.common.outbound import validate_public_url

            try:
                validate_public_url(value, resolve=True)
                if urlsplit(value).query:
                    raise ValueError("Query parameters are not supported.")
            except ValueError as error:
                raise serializers.ValidationError(
                    "Choose a public HTTPS CDN base URL without credentials "
                    "or query parameters."
                ) from error
        return value.rstrip("/")

    def validate(self, attrs):
        current = get_branding()
        if attrs.get("cdn_enabled", current.cdn_enabled) and not attrs.get(
            "cdn_base_url", current.cdn_base_url
        ):
            raise serializers.ValidationError(
                {"cdn_base_url": "A CDN base URL is required before enabling it."}
            )
        return attrs

    def validate_logo(self, upload):
        if upload.size > 2 * 1024 * 1024:
            raise serializers.ValidationError("Choose an image no larger than 2 MB.")
        try:
            with Image.open(upload, formats=("PNG", "JPEG", "WEBP")) as image:
                if max(image.size) > 2048:
                    raise ValueError("Image dimensions exceed the limit.")
                image = ImageOps.exif_transpose(image).convert("RGBA")
                image.thumbnail((512, 512))
                buffer = BytesIO()
                image.save(buffer, format="PNG")
                return buffer.getvalue()
        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
        ) as error:
            raise serializers.ValidationError(
                "Choose a valid PNG, JPEG, or WebP with dimensions up to 2048 by 2048."
            ) from error


@cached_read(get="branding")
class PublicBrandingView(GenericAPIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = BrandingSerializer

    def get(self, request):
        return self.branding_response(get_branding())

    def branding_response(self, branding):
        data = {
            "name": brand_name(branding),
            "currency": branding.currency,
            "seo_title": branding.seo_title,
            "seo_description": branding.seo_description,
            "has_custom_logo": bool(branding.logo),
            "logo_version": hashlib.sha256(logo_bytes(branding)).hexdigest()[:16],
            "cdn_enabled": branding.cdn_enabled,
            "sakura_rain_enabled": branding.sakura_rain_enabled,
            "christmas_enabled": branding.christmas_enabled,
            "new_year_enabled": branding.new_year_enabled,
            "effect_settings": merge_effect_settings(branding.effect_settings),
            "effect_server_time": timezone.now().isoformat(),
            "cdn_base_url": branding.cdn_base_url,
        }
        return Response({"status": "success", "data": data})


class AdminBrandingView(PublicBrandingView):
    authentication_classes = api_settings.DEFAULT_AUTHENTICATION_CLASSES
    permission_classes = (IsAdmin,)
    parser_classes = (JSONParser, MultiPartParser)

    @transaction.atomic
    def patch(self, request):
        serializer = self.get_serializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        fields = dict(serializer.validated_data)
        if fields.pop("reset_logo", False) and "logo" not in fields:
            fields["logo"] = b""
        branding, _ = StorefrontBranding.objects.get_or_create(pk=1)
        branding = StorefrontBranding.objects.select_for_update().get(pk=branding.pk)
        if "effect_settings" in fields:
            merged = merge_effect_settings(
                branding.effect_settings, fields["effect_settings"]
            )
            effects = EffectSettingsSerializer(data=merged)
            effects.is_valid(raise_exception=True)
            fields["effect_settings"] = effects.validated_data
            publish_effect_artwork(
                fields["effect_settings"], branding.effect_settings, request.user
            )
        for name, value in fields.items():
            setattr(branding, name, value)
        branding.save()
        return self.branding_response(branding)


class BrandingLogoView(GenericAPIView):
    throttle_classes = ()
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(responses={(200, "image/png"): OpenApiTypes.BINARY})
    def get(self, request):
        response = HttpResponse(logo_bytes(get_branding()), content_type="image/png")
        response["X-Content-Type-Options"] = "nosniff"
        return response


class BrandingFaviconView(BrandingLogoView):
    """Public, square search favicon independent of uploaded logo aspect ratio."""

    def get(self, request):
        with Image.open(BytesIO(logo_bytes(get_branding()))) as image:
            icon = ImageOps.contain(image.convert("RGBA"), (96, 96))
            square = Image.new("RGBA", (96, 96), (255, 255, 255, 0))
            square.alpha_composite(
                icon, ((96 - icon.width) // 2, (96 - icon.height) // 2)
            )
            output = BytesIO()
            square.save(output, format="PNG")
        response = HttpResponse(output.getvalue(), content_type="image/png")
        response["Cache-Control"] = "public, max-age=3600"
        response["X-Content-Type-Options"] = "nosniff"
        return response
