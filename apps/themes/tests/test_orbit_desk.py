"""Semantic and contrast checks without changing any theme assignment."""

import pytest

from apps.themes.builtins import BUILTIN_THEMES
from apps.themes.services import validate_theme_configuration
from apps.themes.models import Theme, ThemeAssignment, ThemeVersion
from django.core.exceptions import ValidationError
from apps.themes.serializers import ThemeResolveQuerySerializer
from apps.themes.services import _candidate_scopes


def test_seller_panel_is_an_independent_resolution_target():
    serializer = ThemeResolveQuerySerializer(data={"application": "seller_panel"})
    assert serializer.is_valid(), serializer.errors
    scopes = _candidate_scopes(application="seller_panel", seller_id="", campaign_id="", page_id="")
    assert scopes == [("seller_panel", ""), ("global", "")]


def luminance(color):
    values = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in values
    ]
    return sum(
        value * weight
        for value, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True)
    )


def test_orbit_desk_is_a_complete_independent_builtin():
    definitions = [item for item in BUILTIN_THEMES if item["slug"] == "orbit-desk"]
    assert len(definitions) == 1
    theme = definitions[0]
    assert theme["name"] == "Orbit Desk"
    assert theme["supports_dark_mode"] is True
    assert theme["performance_level"] == "balanced"
    validate_theme_configuration(theme["tokens"], theme["component_styles"])
    assert theme["tokens"]["effects"]["blur"] == "24px"
    assert theme["composition_rules"]["allowedScopes"] == ["admin_panel", "seller_panel"]


@pytest.mark.parametrize("scope", ["global", "customer_website", "customer_app", "seller_app", "seller_storefront", "campaign", "landing_page"])
def test_orbit_desk_rejects_non_admin_assignments(scope):
    version = ThemeVersion(theme=Theme(slug="orbit-desk"), composition_rules={"allowedScopes": ["admin_panel", "seller_panel"]})
    assignment = ThemeAssignment(version=version, scope=scope)
    with pytest.raises(ValidationError, match="restricted to its supported panels"):
        assignment.clean()


@pytest.mark.parametrize("scope", ["admin_panel", "seller_panel"])
def test_orbit_desk_accepts_panel_assignment(scope):
    version = ThemeVersion(theme=Theme(slug="orbit-desk"), composition_rules={"allowedScopes": ["admin_panel", "seller_panel"]})
    ThemeAssignment(version=version, scope=scope).clean()


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize(
    "foreground,background",
    [
        ("text", "surface"),
        ("muted", "surface"),
        ("brand", "surface"),
        ("text", "background"),
    ],
)
def test_orbit_desk_normal_text_meets_wcag_aa(mode, foreground, background):
    theme = next(item for item in BUILTIN_THEMES if item["slug"] == "orbit-desk")
    colors = theme["tokens"]["colors"][mode]
    first, second = sorted(
        [luminance(colors[foreground]), luminance(colors[background])]
    )
    assert (second + 0.05) / (first + 0.05) >= 4.5

