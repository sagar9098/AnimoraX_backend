from copy import deepcopy
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from .builtins import BUILTIN_THEMES, deep_merge
from .cache import cache_timeout, resolution_cache_key
from .models import (
    Theme,
    ThemeAssignment,
    ThemePreviewSession,
    ThemePublication,
    ThemeVersion,
)

DEFAULT_THEME_SLUG = "modern"

REQUIRED_TOKEN_CATEGORIES = {
    "colors",
    "typography",
    "spacing",
    "radius",
    "borders",
    "shadows",
    "effects",
    "motion",
    "layout",
    "imagery",
    "icons",
}
REQUIRED_COMPONENTS = {
    "button",
    "input",
    "productCard",
    "header",
    "banner",
    "modal",
    "drawer",
}
REQUIRED_COLORS = {
    "brand",
    "accent",
    "background",
    "surface",
    "text",
    "muted",
    "border",
    "focus",
    "success",
    "warning",
    "danger",
}


def validate_theme_configuration(tokens, component_styles):
    missing = REQUIRED_TOKEN_CATEGORIES.difference(tokens)
    if missing:
        raise ValidationError(
            {"tokens": f"Missing semantic token categories: {sorted(missing)}"}
        )
    colors = tokens.get("colors", {})
    for mode in ("light", "dark"):
        missing_colors = REQUIRED_COLORS.difference(colors.get(mode, {}))
        if missing_colors:
            raise ValidationError(
                {"tokens": (f"{mode} colors are missing: {sorted(missing_colors)}")}
            )
    missing_components = REQUIRED_COMPONENTS.difference(component_styles)
    if missing_components:
        raise ValidationError(
            {
                "component_styles": (
                    f"Missing shared component styles: {sorted(missing_components)}"
                )
            }
        )


@transaction.atomic
def seed_builtin_themes():
    created = 0
    updated = 0
    for definition in BUILTIN_THEMES:
        fields = {
            key: definition[key]
            for key in (
                "name",
                "description",
                "accessibility_status",
                "performance_level",
                "motion_profile",
                "supports_dark_mode",
            )
        }
        theme, was_created = Theme.objects.update_or_create(
            slug=definition["slug"],
            defaults={**fields, "is_builtin": True, "is_enabled": True},
        )
        version = theme.versions.order_by("-number").first()
        version_fields = {
            "tokens": definition["tokens"],
            "component_styles": definition["component_styles"],
            "composition_rules": definition["composition_rules"],
            "fallback_tokens": definition["fallback_tokens"],
            "state": ThemeVersion.State.PUBLISHED,
        }
        if version:
            changed = any(
                getattr(version, key) != value
                for key, value in version_fields.items()
                if key != "state"
            )
            if changed:
                if version.state == ThemeVersion.State.PUBLISHED:
                    version.state = ThemeVersion.State.ARCHIVED
                    version.save(update_fields=("state", "updated_at"))
                number = (
                    theme.versions.aggregate(value=Max("number"))["value"] or 0
                ) + 1
                ThemeVersion.objects.create(
                    theme=theme,
                    number=number,
                    source_version=version,
                    **version_fields,
                )
                created += 1
            else:
                updated += 1
        else:
            ThemeVersion.objects.create(theme=theme, number=1, **version_fields)
            created += 1
        if was_created:
            created += 1
    return created, updated


def _apply_token_overrides(tokens, overrides):
    result = deepcopy(tokens)
    for override in overrides:
        category = result.setdefault(override.category, {})
        path = override.token.split(".")
        cursor = category
        for part in path[:-1]:
            cursor = cursor.setdefault(part, {})
        cursor[path[-1]] = deepcopy(override.value)
    return result


def resolved_version_payload(
    version,
    *,
    mode="light",
    low_end=False,
    reduced_motion=False,
    preview_overrides=None,
):
    if mode not in {"light", "dark"}:
        raise ValidationError({"mode": "Choose light or dark."})
    tokens = _apply_token_overrides(version.tokens, version.token_overrides.all())
    if preview_overrides:
        tokens = deep_merge(tokens, preview_overrides)
    if low_end:
        tokens = deep_merge(tokens, version.fallback_tokens)
    if reduced_motion:
        tokens = deep_merge(
            tokens,
            {
                "motion": {
                    "durationFast": "0ms",
                    "durationBase": "0ms",
                    "durationSlow": "0ms",
                }
            },
        )
    colors = tokens.pop("colors")
    tokens["colors"] = colors[mode]
    return {
        "theme": {
            "id": str(version.theme_id),
            "slug": version.theme.slug,
            "name": version.theme.name,
            "accessibility_status": version.theme.accessibility_status,
            "performance_level": version.theme.performance_level,
            "motion_profile": (
                "quiet" if reduced_motion else version.theme.motion_profile
            ),
        },
        "version": {"id": str(version.id), "number": version.number},
        "mode": mode,
        "tokens": tokens,
        "component_styles": version.component_styles,
        "composition_rules": version.composition_rules,
    }


def _candidate_scopes(*, application, seller_id, campaign_id, page_id):
    candidates = []
    if page_id:
        candidates.append((ThemeAssignment.Scope.LANDING_PAGE, str(page_id)))
    if campaign_id:
        candidates.append((ThemeAssignment.Scope.CAMPAIGN, str(campaign_id)))
    if seller_id:
        candidates.append((ThemeAssignment.Scope.SELLER_STOREFRONT, str(seller_id)))
    candidates.append((application, ""))
    candidates.append((ThemeAssignment.Scope.GLOBAL, ""))
    return candidates


def _eligible_assignments(now):
    return (
        ThemeAssignment.objects.select_related("version__theme")
        .filter(
            state__in=(
                ThemeAssignment.State.ACTIVE,
                ThemeAssignment.State.SCHEDULED,
            ),
            starts_at__lte=now,
            version__state=ThemeVersion.State.PUBLISHED,
            version__theme__is_enabled=True,
            version__theme__accessibility_status=Theme.Accessibility.PASSED,
        )
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
    )


def resolve_theme(
    *,
    application=ThemeAssignment.Scope.CUSTOMER_WEBSITE,
    seller_id="",
    campaign_id="",
    page_id="",
    mode="light",
    low_end=False,
    reduced_motion=False,
):
    if application not in {
        ThemeAssignment.Scope.CUSTOMER_WEBSITE,
        ThemeAssignment.Scope.ADMIN_PANEL,
    }:
        raise ValidationError(
            {"application": "Choose customer_website or admin_panel."}
        )
    candidates = _candidate_scopes(
        application=application,
        seller_id=seller_id,
        campaign_id=campaign_id,
        page_id=page_id,
    )
    key = resolution_cache_key(
        candidates=candidates,
        mode=mode,
        low_end=low_end,
        reduced_motion=reduced_motion,
    )
    cached = cache.get(key)
    if cached is not None:
        return cached
    now = timezone.now()
    queryset = _eligible_assignments(now)
    assignment = None
    for scope, target_id in candidates:
        assignment = (
            queryset.filter(scope=scope, target_id=target_id)
            .order_by("-starts_at", "-priority")
            .first()
        )
        if assignment:
            break
    if assignment:
        version = assignment.version
    else:
        version = (
            ThemeVersion.objects.select_related("theme")
            .filter(
                theme__slug=DEFAULT_THEME_SLUG,
                theme__is_enabled=True,
                theme__accessibility_status=Theme.Accessibility.PASSED,
                state=ThemeVersion.State.PUBLISHED,
            )
            .order_by("-number")
            .first()
        )
    if not version:
        raise ValidationError({"theme": "No eligible published theme is available."})
    payload = resolved_version_payload(
        version,
        mode=mode,
        low_end=low_end,
        reduced_motion=reduced_motion,
    )
    payload["assignment"] = (
        {
            "id": str(assignment.id),
            "scope": assignment.scope,
            "target_id": assignment.target_id,
        }
        if assignment
        else {"id": None, "scope": "built_in_default", "target_id": ""}
    )
    next_schedule = (
        ThemeAssignment.objects.filter(
            state=ThemeAssignment.State.SCHEDULED,
            starts_at__gt=now,
        )
        .filter(
            Q(
                *[Q(scope=scope, target_id=target) for scope, target in candidates],
                _connector=Q.OR,
            )
        )
        .order_by("starts_at")
        .first()
    )
    until = (next_schedule.starts_at - now).total_seconds() if next_schedule else None
    cache.set(key, payload, timeout=cache_timeout(until))
    return payload


def _validate_publishable(version):
    validate_theme_configuration(version.tokens, version.component_styles)
    if not version.theme.is_enabled:
        raise ValidationError({"theme": "This theme is disabled."})
    if version.theme.accessibility_status != Theme.Accessibility.PASSED:
        raise ValidationError(
            {"theme": "Only accessibility-approved themes can be published."}
        )


@transaction.atomic
def publish_theme(*, version, scope, target_id="", effective_at=None, actor=None):
    _validate_publishable(version)
    now = timezone.now()
    effective_at = effective_at or now
    state = (
        ThemeAssignment.State.SCHEDULED
        if effective_at > now
        else ThemeAssignment.State.ACTIVE
    )
    current = (
        ThemeAssignment.objects.select_for_update()
        .filter(
            scope=scope,
            target_id=target_id,
            state=ThemeAssignment.State.ACTIVE,
        )
        .first()
    )
    if state == ThemeAssignment.State.ACTIVE and current:
        current.state = ThemeAssignment.State.INACTIVE
        current.save(update_fields=("state", "updated_at"))
    version.state = ThemeVersion.State.PUBLISHED
    version.save(update_fields=("state", "updated_at"))
    assignment = ThemeAssignment.objects.create(
        scope=scope,
        target_id=target_id,
        version=version,
        state=state,
        starts_at=effective_at,
        created_by=actor,
    )
    publication = ThemePublication.objects.create(
        assignment=assignment,
        version=version,
        previous_version=current.version if current else None,
        action=(
            ThemePublication.Action.SCHEDULE
            if state == ThemeAssignment.State.SCHEDULED
            else ThemePublication.Action.PUBLISH
        ),
        effective_at=effective_at,
        published_by=actor,
    )
    return assignment, publication


@transaction.atomic
def activate_scheduled_assignments(now=None):
    now = now or timezone.now()
    assignments = list(
        ThemeAssignment.objects.select_for_update()
        .filter(
            state=ThemeAssignment.State.SCHEDULED,
            starts_at__lte=now,
        )
        .select_related("version")
        .order_by("starts_at")
    )
    activated = 0
    for assignment in assignments:
        ThemeAssignment.objects.filter(
            scope=assignment.scope,
            target_id=assignment.target_id,
            state=ThemeAssignment.State.ACTIVE,
        ).update(state=ThemeAssignment.State.INACTIVE)
        assignment.state = ThemeAssignment.State.ACTIVE
        assignment.save(update_fields=("state", "updated_at"))
        ThemePublication.objects.create(
            assignment=assignment,
            version=assignment.version,
            action=ThemePublication.Action.PUBLISH,
            effective_at=assignment.starts_at,
            published_by=assignment.created_by,
        )
        activated += 1
    return activated


@transaction.atomic
def rollback_theme(*, assignment, actor=None):
    current = ThemeAssignment.objects.select_for_update().get(pk=assignment.pk)
    publication = (
        current.publications.filter(previous_version__isnull=False)
        .select_related("previous_version")
        .first()
    )
    if not publication:
        raise ValidationError(
            {"assignment": "No previous version is available to restore."}
        )
    current.state = ThemeAssignment.State.INACTIVE
    current.save(update_fields=("state", "updated_at"))
    restored = ThemeAssignment.objects.create(
        scope=current.scope,
        target_id=current.target_id,
        version=publication.previous_version,
        state=ThemeAssignment.State.ACTIVE,
        starts_at=timezone.now(),
        created_by=actor,
    )
    event = ThemePublication.objects.create(
        assignment=restored,
        version=restored.version,
        previous_version=current.version,
        action=ThemePublication.Action.ROLLBACK,
        effective_at=restored.starts_at,
        published_by=actor,
    )
    return restored, event


def create_preview(*, version, actor, mode="light", overrides=None):
    return ThemePreviewSession.objects.create(
        version=version,
        created_by=actor,
        mode=mode,
        overrides=overrides or {},
        expires_at=timezone.now()
        + timedelta(seconds=settings.THEME_PREVIEW_TTL_SECONDS),
    )


def resolve_preview(preview_id, *, actor):
    preview = (
        ThemePreviewSession.objects.select_related("version__theme")
        .filter(id=preview_id, created_by=actor, expires_at__gt=timezone.now())
        .first()
    )
    if not preview:
        raise ValidationError({"preview": "The preview is invalid or expired."})
    return resolved_version_payload(
        preview.version,
        mode=preview.mode,
        preview_overrides=preview.overrides,
    )


@transaction.atomic
def duplicate_theme(*, source, slug, name, actor):
    if Theme.objects.filter(slug=slug).exists():
        raise ValidationError({"slug": "A theme with this slug already exists."})
    latest = source.versions.order_by("-number").first()
    if not latest:
        raise ValidationError({"theme": "The source theme has no version."})
    duplicate = Theme.objects.create(
        slug=slug,
        name=name,
        description=source.description,
        supports_dark_mode=source.supports_dark_mode,
        accessibility_status=Theme.Accessibility.REVIEW,
        performance_level=source.performance_level,
        motion_profile=source.motion_profile,
    )
    version = ThemeVersion.objects.create(
        theme=duplicate,
        number=1,
        tokens=latest.tokens,
        component_styles=latest.component_styles,
        composition_rules=latest.composition_rules,
        fallback_tokens=latest.fallback_tokens,
        source_version=latest,
        created_by=actor,
    )
    return duplicate, version


@transaction.atomic
def import_theme(*, data, actor):
    if Theme.objects.filter(slug=data["slug"]).exists():
        raise ValidationError({"slug": "A theme with this slug already exists."})
    version_data = data.get("version") or {}
    validate_theme_configuration(
        version_data.get("tokens") or {},
        version_data.get("component_styles") or {},
    )
    theme = Theme.objects.create(
        slug=data["slug"],
        name=data["name"],
        description=data.get("description", ""),
        supports_dark_mode=data.get("supports_dark_mode", True),
        accessibility_status=Theme.Accessibility.REVIEW,
        performance_level=data.get("performance_level", Theme.Performance.BALANCED),
        motion_profile=data.get("motion_profile", Theme.Motion.BALANCED),
    )
    version = ThemeVersion.objects.create(
        theme=theme,
        number=1,
        tokens=version_data["tokens"],
        component_styles=version_data["component_styles"],
        composition_rules=version_data.get("composition_rules", {}),
        fallback_tokens=version_data.get("fallback_tokens", {}),
        created_by=actor,
    )
    return theme, version


def export_theme(theme):
    version = theme.versions.order_by("-number").first()
    if not version:
        raise ValidationError({"theme": "The theme has no version."})
    return {
        "schema_version": 1,
        "slug": theme.slug,
        "name": theme.name,
        "description": theme.description,
        "supports_dark_mode": theme.supports_dark_mode,
        "performance_level": theme.performance_level,
        "motion_profile": theme.motion_profile,
        "version": {
            "tokens": version.tokens,
            "component_styles": version.component_styles,
            "composition_rules": version.composition_rules,
            "fallback_tokens": version.fallback_tokens,
        },
    }


@transaction.atomic
def reset_version(version):
    if version.state != ThemeVersion.State.DRAFT:
        raise ValidationError(
            {"version": "Only draft versions can be reset to defaults."}
        )
    source = version.source_version
    if not source and version.theme.is_builtin:
        definition = next(
            item for item in BUILTIN_THEMES if item["slug"] == version.theme.slug
        )
        version.tokens = definition["tokens"]
        version.component_styles = definition["component_styles"]
        version.composition_rules = definition["composition_rules"]
        version.fallback_tokens = definition["fallback_tokens"]
    elif source:
        version.tokens = source.tokens
        version.component_styles = source.component_styles
        version.composition_rules = source.composition_rules
        version.fallback_tokens = source.fallback_tokens
    else:
        raise ValidationError({"version": "No defaults are available."})
    version.token_overrides.all().delete()
    version.save()
    return version
