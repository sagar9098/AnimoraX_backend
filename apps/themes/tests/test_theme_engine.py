import json
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.themes.models import (
    Theme,
    ThemeAssignment,
    ThemePreviewSession,
    ThemePublication,
    ThemeTokenOverride,
    ThemeVersion,
)
from apps.themes.services import (
    REQUIRED_COMPONENTS,
    REQUIRED_TOKEN_CATEGORIES,
    activate_scheduled_assignments,
    create_preview,
    publish_theme,
    resolve_preview,
    resolve_theme,
    rollback_theme,
)

pytestmark = pytest.mark.django_db

BUILTIN_SLUGS = {
    "orbit-desk",
    "admin-hub",
    "modern",
    "skeuomorphism",
    "neomorphism",
    "glassmorphism",
    "claymorphism",
    "minimalism",
    "maximalism",
    "brutalism",
    "liquid-glass",
    "bento-grid",
    "spatial-ui",
}


@pytest.fixture(autouse=True)
def clear_theme_cache(db):
    if not Theme.objects.filter(is_builtin=True).exists():
        from importlib import import_module

        from django.apps import apps

        import_module("apps.themes.migrations.0002_seed_builtin_themes").seed_themes(
            apps, None
        )
    cache.clear()


@pytest.fixture
def superadmin():
    return User.objects.create_superuser(
        email="theme-superadmin@example.com",
        password="Strong-test-password-123",
    )


@pytest.fixture
def admin_client(superadmin):
    client = APIClient()
    client.force_authenticate(superadmin)
    return client


def version(slug):
    return ThemeVersion.objects.select_related("theme").get(theme__slug=slug, number=1)


def test_all_builtins_share_semantic_contracts():
    themes = Theme.objects.filter(is_builtin=True)
    assert set(themes.values_list("slug", flat=True)) == BUILTIN_SLUGS
    assert themes.filter(accessibility_status="passed").count() == len(BUILTIN_SLUGS)
    for theme in themes:
        current = theme.versions.get(number=1)
        assert REQUIRED_TOKEN_CATEGORIES.issubset(current.tokens)
        assert REQUIRED_COMPONENTS.issubset(current.component_styles)
        assert set(current.tokens["colors"]) == {"light", "dark"}
        assert current.composition_rules["mobileReadingOrder"] == "content-first"
        assert current.fallback_tokens["motion"]["durationBase"] == "0ms"

    resolved = resolve_theme()
    assert resolved["theme"]["slug"] == "modern"
    assert resolved["assignment"]["scope"] == "built_in_default"


def test_resolution_priority_and_scope_isolation(superadmin):
    publish_theme(
        version=version("minimalism"),
        scope=ThemeAssignment.Scope.GLOBAL,
        actor=superadmin,
    )
    publish_theme(
        version=version("brutalism"),
        scope=ThemeAssignment.Scope.CUSTOMER_WEBSITE,
        actor=superadmin,
    )
    publish_theme(
        version=version("bento-grid"),
        scope=ThemeAssignment.Scope.SELLER_STOREFRONT,
        target_id="seller-7",
        actor=superadmin,
    )
    publish_theme(
        version=version("maximalism"),
        scope=ThemeAssignment.Scope.CAMPAIGN,
        target_id="summer",
        actor=superadmin,
    )
    publish_theme(
        version=version("glassmorphism"),
        scope=ThemeAssignment.Scope.LANDING_PAGE,
        target_id="launch",
        actor=superadmin,
    )
    publish_theme(
        version=version("skeuomorphism"),
        scope=ThemeAssignment.Scope.ADMIN_PANEL,
        actor=superadmin,
    )

    assert resolve_theme(page_id="launch")["theme"]["slug"] == "glassmorphism"
    assert resolve_theme(campaign_id="summer")["theme"]["slug"] == "maximalism"
    assert resolve_theme(seller_id="seller-7")["theme"]["slug"] == "bento-grid"
    assert resolve_theme(seller_id="other")["theme"]["slug"] == "brutalism"
    assert resolve_theme(application="admin_panel")["theme"]["slug"] == "skeuomorphism"


def test_publication_invalidates_cache_schedule_and_rollback(superadmin):
    first, _ = publish_theme(
        version=version("minimalism"),
        scope=ThemeAssignment.Scope.GLOBAL,
        actor=superadmin,
    )
    assert resolve_theme()["theme"]["slug"] == "minimalism"
    second, _ = publish_theme(
        version=version("brutalism"),
        scope=ThemeAssignment.Scope.GLOBAL,
        actor=superadmin,
    )
    assert first.__class__.objects.get(pk=first.pk).state == "inactive"
    assert resolve_theme()["theme"]["slug"] == "brutalism"

    restored, event = rollback_theme(assignment=second, actor=superadmin)
    assert event.action == ThemePublication.Action.ROLLBACK
    assert restored.version.theme.slug == "minimalism"
    assert resolve_theme()["theme"]["slug"] == "minimalism"
    with pytest.raises(TypeError, match="immutable"):
        event.save()

    scheduled, event = publish_theme(
        version=version("glassmorphism"),
        scope=ThemeAssignment.Scope.CUSTOMER_WEBSITE,
        effective_at=timezone.now() + timedelta(hours=1),
        actor=superadmin,
    )
    assert scheduled.state == "scheduled"
    assert event.action == "schedule"
    scheduled.starts_at = timezone.now() - timedelta(seconds=1)
    scheduled.save(update_fields=("starts_at", "updated_at"))
    assert activate_scheduled_assignments() == 1
    scheduled.refresh_from_db()
    assert scheduled.state == "active"
    assert resolve_theme()["theme"]["slug"] == "glassmorphism"


def test_published_payload_is_immutable_and_theme_disable_invalidates_cache(
    superadmin,
):
    published = version("liquid-glass")
    assignment, _ = publish_theme(
        version=published,
        scope=ThemeAssignment.Scope.GLOBAL,
        actor=superadmin,
    )
    assert resolve_theme()["theme"]["slug"] == "liquid-glass"
    published.tokens = {**published.tokens, "effects": {"blur": "999px"}}
    with pytest.raises(TypeError, match="immutable"):
        published.save()
    with pytest.raises(ValidationError, match="draft"):
        ThemeTokenOverride.objects.create(
            version=version("liquid-glass"),
            category="effects",
            token="blur",
            value="999px",
        )

    theme = assignment.version.theme
    theme.is_enabled = False
    theme.save(update_fields=("is_enabled", "updated_at"))
    assert resolve_theme()["theme"]["slug"] == "modern"


def test_preview_override_expiry_and_device_fallbacks(superadmin):
    liquid = version("liquid-glass")
    publish_theme(
        version=liquid,
        scope=ThemeAssignment.Scope.GLOBAL,
        actor=superadmin,
    )
    rich = resolve_theme(mode="dark")
    fallback = resolve_theme(mode="dark", low_end=True, reduced_motion=True)
    assert rich["tokens"]["effects"]["blur"] == "28px"
    assert fallback["tokens"]["effects"]["blur"] == "0px"
    assert fallback["tokens"]["motion"]["durationBase"] == "0ms"
    assert fallback["theme"]["motion_profile"] == "quiet"

    preview = create_preview(
        version=liquid,
        actor=superadmin,
        overrides={"colors": {"light": {"brand": "#123456"}}},
    )
    payload = resolve_preview(preview.id, actor=superadmin)
    assert payload["tokens"]["colors"]["brand"] == "#123456"
    ThemePreviewSession.objects.filter(pk=preview.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    with pytest.raises(ValidationError, match="expired"):
        resolve_preview(preview.id, actor=superadmin)


def test_superadmin_duplicate_override_reset_export_and_import(
    admin_client, superadmin
):
    guest = APIClient().get("/api/v1/admin/themes/gallery/")
    assert guest.status_code == 401
    source = Theme.objects.get(slug="minimalism")
    duplicated = admin_client.post(
        f"/api/v1/admin/themes/gallery/{source.id}/duplicate/",
        {"slug": "calm-market", "name": "Calm Market"},
        format="json",
    )
    assert duplicated.status_code == 201, duplicated.json()
    custom = Theme.objects.get(slug="calm-market")
    draft = custom.versions.get()
    assert draft.state == "draft"
    override = admin_client.post(
        "/api/v1/admin/themes/token-overrides/",
        {
            "version": str(draft.id),
            "category": "colors",
            "token": "light.brand",
            "value": "#0055aa",
        },
        format="json",
    )
    assert override.status_code == 201, override.json()
    assert ThemeTokenOverride.objects.filter(version=draft).count() == 1
    reset = admin_client.post(
        f"/api/v1/admin/themes/versions/{draft.id}/reset/",
        {},
        format="json",
    )
    assert reset.status_code == 200, reset.json()
    assert ThemeTokenOverride.objects.filter(version=draft).count() == 0

    exported = admin_client.get(f"/api/v1/admin/themes/gallery/{custom.id}/export/")
    assert exported.status_code == 200, exported.json()
    config = exported.json()["data"]
    config["slug"] = "calm-market-imported"
    config["name"] = "Calm Market Imported"
    imported = admin_client.post(
        "/api/v1/admin/themes/gallery/import/", config, format="json"
    )
    assert imported.status_code == 201, imported.json()
    imported_theme = Theme.objects.get(slug="calm-market-imported")
    assert imported_theme.accessibility_status == "review"
    with pytest.raises(ValidationError, match="accessibility"):
        publish_theme(
            version=imported_theme.versions.get(),
            scope=ThemeAssignment.Scope.GLOBAL,
            actor=superadmin,
        )


def test_public_resolver_and_owned_preview_api(admin_client):
    gallery = APIClient().get("/api/v1/themes/gallery/")
    resolved = APIClient().get(
        "/api/v1/themes/resolve/",
        {"mode": "dark", "low_end": "true", "reduced_motion": "true"},
    )
    assert gallery.status_code == 200
    assert len(gallery.json()["data"]) == len(BUILTIN_SLUGS)
    assert resolved.status_code == 200, resolved.json()
    assert resolved.json()["data"]["mode"] == "dark"

    minimal = version("minimalism")
    preview = admin_client.post(
        f"/api/v1/admin/themes/versions/{minimal.id}/preview/",
        {"mode": "light", "overrides": {}},
        format="json",
    )
    assert preview.status_code == 201, preview.json()
    preview_id = preview.json()["data"]["id"]
    rendered = admin_client.get(f"/api/v1/admin/themes/previews/{preview_id}/")
    assert rendered.status_code == 200, rendered.json()
    assert rendered.json()["data"]["theme"]["slug"] == "minimalism"


def test_superadmin_history_lists_use_the_standard_success_envelope(admin_client):
    assignments = admin_client.get("/api/v1/admin/themes/assignments/")
    publications = admin_client.get("/api/v1/admin/themes/publications/")

    assert assignments.status_code == 200
    assert assignments.json()["status"] == "success"
    assert assignments.json()["data"]["results"] == []
    assert publications.status_code == 200
    assert publications.json()["status"] == "success"
    assert publications.json()["data"]["results"] == []


def test_superadmin_theme_control_screen_operates_full_workflow(superadmin):
    client = Client()
    client.force_login(superadmin)
    control_url = reverse("admin:themes_theme_control")
    page = client.get(control_url)
    assert page.status_code == 200
    assert b"Theme control" in page.content
    assert b"Desktop" in page.content
    assert b"Tablet" in page.content
    assert b"Mobile" in page.content
    assert page.content.count(b'class="theme-card"') == len(BUILTIN_SLUGS)

    minimal = version("minimalism")
    preview = client.post(
        control_url,
        {
            "action": "preview",
            "version": str(minimal.pk),
            "mode": "dark",
        },
    )
    assert preview.status_code == 302
    preview_page = client.get(preview["Location"])
    assert b"Private preview: Minimalism" in preview_page.content

    duplicated = client.post(
        control_url,
        {
            "action": "duplicate",
            "theme": str(minimal.theme_id),
            "name": "Admin Calm",
            "slug": "admin-calm",
        },
    )
    assert duplicated.status_code == 302
    assert Theme.objects.filter(slug="admin-calm").exists()

    published = client.post(
        control_url,
        {
            "action": "publish",
            "version": str(minimal.pk),
            "scope": ThemeAssignment.Scope.GLOBAL,
            "target_id": "",
            "timing": "now",
        },
    )
    assert published.status_code == 302
    first = ThemeAssignment.objects.get(
        scope=ThemeAssignment.Scope.GLOBAL,
        state=ThemeAssignment.State.ACTIVE,
    )
    brutalism = version("brutalism")
    client.post(
        control_url,
        {
            "action": "publish",
            "version": str(brutalism.pk),
            "scope": ThemeAssignment.Scope.GLOBAL,
            "target_id": "",
            "timing": "now",
        },
    )
    current = ThemeAssignment.objects.get(
        scope=ThemeAssignment.Scope.GLOBAL,
        state=ThemeAssignment.State.ACTIVE,
    )
    assert current.version == brutalism
    assert ThemeAssignment.objects.get(pk=first.pk).state == "inactive"
    rolled_back = client.post(
        control_url,
        {"action": "rollback", "assignment": str(current.pk)},
    )
    assert rolled_back.status_code == 302
    assert resolve_theme()["theme"]["slug"] == "minimalism"

    exported = client.post(
        control_url,
        {"action": "export", "theme": str(minimal.theme_id)},
    )
    assert exported.status_code == 200
    configuration = exported.json()
    configuration["slug"] = "admin-imported"
    configuration["name"] = "Admin Imported"
    imported = client.post(
        control_url,
        {"action": "import", "configuration": json.dumps(configuration)},
    )
    assert imported.status_code == 302
    assert Theme.objects.filter(
        slug="admin-imported",
        accessibility_status=Theme.Accessibility.REVIEW,
    ).exists()

    staff = get_user_model().objects.create_user(
        email="theme-staff@example.com",
        password="Strong-test-password-123",
        is_staff=True,
    )
    client.force_login(staff)
    denied = client.get(control_url)
    assert denied.status_code == 403
