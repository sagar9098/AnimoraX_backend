from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.common.media import can_access_media
from apps.common.models import MediaAsset
from apps.storefront.models import StorefrontBranding

pytestmark = pytest.mark.django_db
PATH = "/api/v1/admin/storefront/branding/"


@pytest.fixture
def admin():
    user = User.objects.create_superuser(
        email="dynamic-effects@example.test", password="Effects-123!"
    )
    client = APIClient()
    client.force_authenticate(user)
    return client, user


def test_effect_settings_merge_without_erasing_other_effects(admin):
    client, _ = admin
    result = client.patch(
        PATH,
        {
            "effect_settings": {
                "christmas": {
                    "hero_title": "Gifts for your people",
                    "ribbon_href": "/campaigns/winter",
                    "particle_count": 30,
                }
            }
        },
        format="json",
    )
    assert result.status_code == 200, result.data
    assert (
        client.patch(
            PATH,
            {
                "effect_settings": {
                    "sakura": {"particle_color": "#cc4488"},
                    "priority": "sakura",
                }
            },
            format="json",
        ).status_code
        == 200
    )
    config = (
        APIClient().get("/api/v1/storefront/branding/").data["data"]["effect_settings"]
    )
    assert config["christmas"]["hero_title"] == "Gifts for your people"
    assert config["christmas"]["particle_count"] == 30
    assert config["christmas"]["hero_enabled"] is True
    assert config["sakura"]["particle_color"] == "#cc4488"
    assert config["priority"] == "sakura"


@pytest.mark.parametrize(
    "patch",
    [
        {"christmas": {"particle_count": 10000}},
        {"christmas": {"mobile_particle_count": 25}},
        {"sakura": {"particle_color": "red;display:none"}},
        {"christmas": {"hero_href": "//example.com"}},
        {"christmas": {"ribbon_href": "javascript:alert(1)"}},
        {"christmas": {"hero_image_url": "http://127.0.0.1/image.png"}},
        {"christmas": {"corner_image_url": "/images/../private.png"}},
        {"christmas": {"corner_image_url": "/images/%2e%2e/private.png"}},
        {"sakura": {"unknown": True}},
        {"christmas": {"particle_color_mode": "unrestricted"}},
        {
            "christmas": {
                "starts_at": "2026-12-26T00:00:00Z",
                "ends_at": "2026-12-20T00:00:00Z",
            }
        },
    ],
)
def test_effects_reject_unbounded_or_unsafe_configuration(admin, patch):
    client, _ = admin
    assert (
        client.patch(PATH, {"effect_settings": patch}, format="json").status_code == 400
    )


def test_theme_colour_mode_defaults_and_admin_override(admin):
    client, _ = admin
    config = (
        APIClient().get("/api/v1/storefront/branding/").data["data"]["effect_settings"]
    )
    assert config["christmas"]["particle_color_mode"] == "theme"
    result = client.patch(
        PATH,
        {
            "effect_settings": {
                "christmas": {
                    "particle_color_mode": "custom",
                    "particle_color": "#123456",
                }
            }
        },
        format="json",
    )
    assert result.status_code == 200
    saved = StorefrontBranding.objects.get(pk=1).effect_settings["christmas"]
    assert saved["particle_color_mode"] == "custom"
    assert saved["particle_color"] == "#123456"


def test_partial_schedule_validation_uses_saved_start(admin):
    client, _ = admin
    assert (
        client.patch(
            PATH,
            {"effect_settings": {"christmas": {"starts_at": "2026-12-20T00:00:00Z"}}},
            format="json",
        ).status_code
        == 200
    )
    assert (
        client.patch(
            PATH,
            {"effect_settings": {"christmas": {"ends_at": "2026-12-19T00:00:00Z"}}},
            format="json",
        ).status_code
        == 400
    )
    assert (
        StorefrontBranding.objects.get(pk=1).effect_settings["christmas"]["ends_at"]
        is None
    )


def test_artwork_is_public_only_after_validated_publish_and_not_after_removal(admin):
    client, user = admin
    asset = MediaAsset.objects.create(
        owner=user,
        purpose="storefront_image",
        original_name="hero.webp",
        content_type="image/webp",
        expected_size=10,
        storage_key="effects-test.webp",
        status="clean",
        expires_at=timezone.now() + timedelta(days=1),
    )
    assert not can_access_media(AnonymousUser(), asset)
    response = client.patch(
        PATH,
        {"effect_settings": {"christmas": {"hero_asset_id": str(asset.pk)}}},
        format="json",
    )
    assert response.status_code == 200, response.data
    asset.refresh_from_db()
    assert asset.claim_type == "storefront_effect"
    assert can_access_media(AnonymousUser(), asset)
    assert (
        client.patch(
            PATH,
            {"effect_settings": {"christmas": {"hero_asset_id": None}}},
            format="json",
        ).status_code
        == 200
    )
    assert not can_access_media(AnonymousUser(), asset)


def test_wrong_owner_or_unclean_artwork_cannot_be_published(admin):
    client, user = admin
    other = User.objects.create_user(email="other-art@example.test")
    asset = MediaAsset.objects.create(
        owner=other,
        purpose="storefront_image",
        original_name="tree.webp",
        content_type="image/webp",
        expected_size=10,
        storage_key="other-tree.webp",
        status="clean",
        expires_at=timezone.now() + timedelta(days=1),
    )
    data = {
        "christmas_enabled": True,
        "effect_settings": {"christmas": {"tree_asset_id": str(asset.pk)}},
    }
    assert client.patch(PATH, data, format="json").status_code == 400
    assert not StorefrontBranding.objects.exists()
    asset.owner = user
    asset.status = "quarantined"
    asset.save()
    assert client.patch(PATH, data, format="json").status_code == 400


def test_non_admin_cannot_upload_storefront_artwork():
    user = User.objects.create_user(email="no-art-access@example.test")
    client = APIClient()
    client.force_authenticate(user)
    result = client.post(
        "/api/v1/uploads/",
        {
            "purpose": "storefront_image",
            "original_name": "scene.webp",
            "content_type": "image/webp",
            "size": 100,
        },
        format="json",
    )
    assert result.status_code == 403


@pytest.mark.parametrize("effect", ["new_year"])
def test_new_year_artwork_publishing_and_independent_configuration(admin, effect):
    client, user = admin
    asset = MediaAsset.objects.create(
        owner=user,
        purpose="storefront_image",
        original_name="new-year.webp",
        content_type="image/webp",
        expected_size=10,
        storage_key="new-year-test.webp",
        status="clean",
        expires_at=timezone.now() + timedelta(days=1),
    )
    response = client.patch(
        PATH,
        {
            "new_year_enabled": True,
            "effect_settings": {
                "priority": "new_year",
                effect: {
                    "hero_title": "Welcome 2028",
                    "fireworks_count": 5,
                    "mobile_fireworks_count": 2,
                    "hero_asset_id": str(asset.pk),
                },
            },
        },
        format="json",
    )
    assert response.status_code == 200, response.data
    asset.refresh_from_db()
    assert can_access_media(AnonymousUser(), asset)
    public = APIClient().get("/api/v1/storefront/branding/").data["data"]
    assert public["new_year_enabled"] is True
    assert public["effect_settings"][effect]["hero_title"] == "Welcome 2028"
    assert public["effect_settings"][effect]["fireworks_count"] == 5
    assert (
        public["effect_settings"]["christmas"]["hero_title"]
        == "Christmas gifting, your way"
    )
    assert (
        client.patch(
            PATH, {"effect_settings": {effect: {"hero_asset_id": None}}}, format="json"
        ).status_code
        == 200
    )
    assert not can_access_media(AnonymousUser(), asset)


@pytest.mark.parametrize(
    "values",
    [
        {"fireworks_count": 7},
        {"fireworks_count": 1, "mobile_fireworks_count": 2},
        {"mobile_fireworks_count": 4},
        {"fireworks_size": 1000},
        {"fireworks_interval_seconds": 1},
        {"fireworks_opacity": 1},
        {"hero_href": "//evil.test"},
    ],
)
def test_new_year_rejects_unbounded_fireworks(admin, values):
    client, _ = admin
    assert (
        client.patch(
            PATH, {"effect_settings": {"new_year": values}}, format="json"
        ).status_code
        == 400
    )
