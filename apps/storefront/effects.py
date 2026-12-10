"""Validated, bounded storefront decoration settings and published artwork."""

from copy import deepcopy
from urllib.parse import unquote, urlsplit
from uuid import UUID

from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.common import api_serializers as serializers
from apps.common.models import MediaAsset
from apps.common.outbound import validate_public_url

COMMON_DEFAULTS = {
    "desktop_enabled": True,
    "mobile_enabled": True,
    "homepage_only": False,
    "starts_at": None,
    "ends_at": None,
    "particle_count": 24,
    "mobile_particle_count": 12,
    "speed_seconds": 16,
    "size_px": 4,
    "opacity": 0.65,
    "drift_px": 50,
    "particle_color": "#ffffff",
    "particle_color_mode": "custom",
    "particle_image_url": "",
    "particle_asset_id": None,
}
DEFAULT_EFFECT_SETTINGS = {
    "priority": "christmas",
    "christmas": {
        **COMMON_DEFAULTS,
        "snow_enabled": True,
        "particle_color_mode": "theme",
        "corners_enabled": True,
        "corner_size": 220,
        "corner_image_url": "/images/effects/christmas-corner.webp",
        "corner_asset_id": None,
        "tree_enabled": True,
        "tree_mobile_enabled": False,
        "tree_image_url": "/images/effects/christmas-tree.webp",
        "tree_asset_id": None,
        "tree_size": 240,
        "tree_opacity": 0.45,
        "tree_position": "left",
        "ribbon_enabled": True,
        "ribbon_dismissible": True,
        "ribbon_text": "A little Christmas magic, a gift for everyone",
        "ribbon_link_label": "Explore gifts",
        "ribbon_href": "/shop",
        "hero_enabled": True,
        "hero_title": "Christmas gifting, your way",
        "hero_description": (
            "Thoughtful finds for the people who make your season special."
        ),
        "hero_eyebrow": "The Christmas edit",
        "hero_cta_label": "Explore gifts",
        "hero_href": "/shop",
        "hero_image_url": "/images/effects/christmas-hero.webp",
        "hero_asset_id": None,
    },
    "sakura": {
        **COMMON_DEFAULTS,
        "particle_count": 18,
        "mobile_particle_count": 10,
        "size_px": 10,
        "particle_color": "#ed97b5",
        "highlight_color": "#ffe1eb",
    },
}
# Separate settings preserve Christmas campaigns when New Year is edited.
DEFAULT_EFFECT_SETTINGS["new_year"] = {
    **deepcopy(DEFAULT_EFFECT_SETTINGS["christmas"]),
    "snow_enabled": True,
    "corners_enabled": False,
    "tree_enabled": False,
    "tree_image_url": "",
    "particle_color": "#d6ad52",
    "hero_title": "Hello 2027. A fresh start.",
    "hero_description": (
        "Discover thoughtful gifts and everyday favourites for the year ahead."
    ),
    "hero_eyebrow": "The New Year edit",
    "hero_cta_label": "Shop New Year",
    "hero_image_url": "/images/effects/new-year-hero.webp",
    "ribbon_text": "New beginnings, thoughtful finds",
    "ribbon_link_label": "Explore the New Year edit",
    "fireworks_enabled": True,
    "fireworks_count": 4,
    "mobile_fireworks_count": 2,
    "fireworks_interval_seconds": 8,
    "fireworks_size": 140,
    "fireworks_opacity": 0.55,
}


def merge_effect_settings(current, update=None):
    merged = deepcopy(DEFAULT_EFFECT_SETTINGS)
    for source in (current or {}, update or {}):
        for key, value in source.items():
            if key in ("christmas", "sakura", "new_year"):
                merged[key].update(value)
            else:
                merged[key] = value
    return merged


class SitePathField(serializers.CharField):
    def __init__(self, **kwargs):
        super().__init__(max_length=500, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if (
            not value.startswith("/")
            or value.startswith("//")
            or "\\" in value
            or any(ord(c) < 32 for c in value)
        ):
            raise serializers.ValidationError(
                "Choose a path on this website, such as /shop."
            )
        return value


class ArtworkURLField(serializers.CharField):
    def __init__(self, **kwargs):
        super().__init__(max_length=1000, allow_blank=True, **kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        if not value:
            return value
        if (
            value.startswith("/images/")
            and "\\" not in value
            and not any(ord(c) < 32 for c in value)
        ):
            path = unquote(urlsplit(value).path)
            if (
                "\\" not in path
                and not any(ord(c) < 32 for c in path)
                and not any(part in (".", "..") for part in path.split("/"))
            ):
                return value
        try:
            validate_public_url(value, resolve=False)
        except ValueError as error:
            raise serializers.ValidationError(
                "Use a public HTTPS image URL or /images/path."
            ) from error
        return value


class ScheduleField(serializers.DateTimeField):
    def to_internal_value(self, value):
        return super().to_internal_value(value).isoformat()


class ParticleSettingsSerializer(serializers.Serializer):
    desktop_enabled = serializers.BooleanField(required=False)
    mobile_enabled = serializers.BooleanField(required=False)
    homepage_only = serializers.BooleanField(required=False)
    starts_at = ScheduleField(required=False, allow_null=True)
    ends_at = ScheduleField(required=False, allow_null=True)
    particle_count = serializers.IntegerField(min_value=1, max_value=60, required=False)
    mobile_particle_count = serializers.IntegerField(
        min_value=1, max_value=24, required=False
    )
    speed_seconds = serializers.IntegerField(min_value=5, max_value=60, required=False)
    size_px = serializers.IntegerField(min_value=2, max_value=24, required=False)
    drift_px = serializers.IntegerField(min_value=0, max_value=150, required=False)
    opacity = serializers.FloatField(min_value=0.1, max_value=1, required=False)
    particle_color = serializers.RegexField(r"^#[0-9a-fA-F]{6}$", required=False)
    particle_color_mode = serializers.ChoiceField(
        choices=("theme", "custom"), required=False
    )
    particle_image_url = ArtworkURLField(required=False)
    particle_asset_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs):
        start, end = attrs.get("starts_at"), attrs.get("ends_at")
        if start and end and parse_datetime(start) >= parse_datetime(end):
            raise serializers.ValidationError({"ends_at": "End must be after start."})
        if attrs.get("mobile_particle_count", 1) > attrs.get("particle_count", 60):
            raise serializers.ValidationError(
                {"mobile_particle_count": "Mobile count cannot exceed desktop count."}
            )
        # UUID values must remain portable JSON scalars on both supported databases.
        for key, value in attrs.items():
            if isinstance(value, UUID):
                attrs[key] = str(value)
        return attrs


class ChristmasSettingsSerializer(ParticleSettingsSerializer):
    tree_enabled = serializers.BooleanField(required=False)
    tree_mobile_enabled = serializers.BooleanField(required=False)
    tree_image_url = ArtworkURLField(required=False)
    tree_asset_id = serializers.UUIDField(required=False, allow_null=True)
    tree_size = serializers.IntegerField(min_value=80, max_value=360, required=False)
    tree_opacity = serializers.FloatField(min_value=0.1, max_value=1, required=False)
    tree_position = serializers.ChoiceField(choices=("left", "right"), required=False)
    snow_enabled = serializers.BooleanField(required=False)
    corners_enabled = serializers.BooleanField(required=False)
    corner_size = serializers.IntegerField(min_value=80, max_value=280, required=False)
    corner_image_url = ArtworkURLField(required=False)
    corner_asset_id = serializers.UUIDField(required=False, allow_null=True)
    ribbon_enabled = serializers.BooleanField(required=False)
    ribbon_dismissible = serializers.BooleanField(required=False)
    ribbon_text = serializers.CharField(
        max_length=180, required=False, allow_blank=True
    )
    ribbon_link_label = serializers.CharField(
        max_length=60, required=False, allow_blank=True
    )
    ribbon_href = SitePathField(required=False)
    hero_enabled = serializers.BooleanField(required=False)
    hero_title = serializers.CharField(max_length=120, required=False)
    hero_description = serializers.CharField(
        max_length=320, required=False, allow_blank=True
    )
    hero_eyebrow = serializers.CharField(
        max_length=80, required=False, allow_blank=True
    )
    hero_cta_label = serializers.CharField(max_length=60, required=False)
    hero_href = SitePathField(required=False)
    hero_image_url = ArtworkURLField(required=False)
    hero_asset_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("hero_enabled") and not (
            attrs.get("hero_image_url") or attrs.get("hero_asset_id")
        ):
            raise serializers.ValidationError(
                {"hero_image_url": "Choose artwork before enabling the festive hero."}
            )
        return attrs


class NewYearSettingsSerializer(ChristmasSettingsSerializer):
    fireworks_enabled = serializers.BooleanField(required=False)
    fireworks_count = serializers.IntegerField(min_value=1, max_value=6, required=False)
    mobile_fireworks_count = serializers.IntegerField(
        min_value=1, max_value=3, required=False
    )
    fireworks_interval_seconds = serializers.IntegerField(
        min_value=5, max_value=30, required=False
    )
    fireworks_size = serializers.IntegerField(
        min_value=60, max_value=220, required=False
    )
    fireworks_opacity = serializers.FloatField(
        min_value=0.1, max_value=0.8, required=False
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("mobile_fireworks_count", 1) > attrs.get("fireworks_count", 6):
            raise serializers.ValidationError(
                {"mobile_fireworks_count": "Mobile count cannot exceed desktop count."}
            )
        return attrs


class SakuraSettingsSerializer(ParticleSettingsSerializer):
    highlight_color = serializers.RegexField(r"^#[0-9a-fA-F]{6}$", required=False)


class EffectSettingsSerializer(serializers.Serializer):
    priority = serializers.ChoiceField(
        choices=("christmas", "sakura", "new_year"), required=False
    )
    christmas = ChristmasSettingsSerializer(required=False)
    new_year = NewYearSettingsSerializer(required=False)
    sakura = SakuraSettingsSerializer(required=False)


def publish_effect_artwork(settings, previous, owner):
    """Only clean, owned artwork may become publicly readable through settings."""
    old_ids = {
        value
        for effect in (previous or {}).values()
        if isinstance(effect, dict)
        for key, value in effect.items()
        if key.endswith("_asset_id") and value
    }
    ids = {
        value
        for effect in settings.values()
        if isinstance(effect, dict)
        for key, value in effect.items()
        if key.endswith("_asset_id") and value
    }
    for asset_id in sorted(ids - old_ids):
        asset = MediaAsset.objects.select_for_update().filter(pk=asset_id).first()
        if (
            not asset
            or asset.owner_id != owner.pk
            or asset.purpose != MediaAsset.Purpose.STOREFRONT_IMAGE
            or asset.status != MediaAsset.Status.CLEAN
        ):
            raise serializers.ValidationError(
                {
                    "effect_settings": (
                        "Choose clean storefront artwork uploaded by your account."
                    )
                }
            )
        if asset.claimed_at and asset.claim_type != "storefront_effect":
            raise serializers.ValidationError(
                {"effect_settings": "This artwork is already used elsewhere."}
            )
        asset.claimed_at = timezone.now()
        asset.claim_type = "storefront_effect"
        asset.claim_id = UUID(int=1)
        asset.save(update_fields=("claimed_at", "claim_type", "claim_id"))


def effect_artwork_query(asset_id):
    query = Q()
    for effect, slots in (
        ("christmas", ("hero", "corner", "tree", "particle")),
        ("new_year", ("hero", "corner", "tree", "particle")),
        ("sakura", ("particle",)),
    ):
        for slot in slots:
            query |= Q(**{f"effect_settings__{effect}__{slot}_asset_id": str(asset_id)})
    return query
