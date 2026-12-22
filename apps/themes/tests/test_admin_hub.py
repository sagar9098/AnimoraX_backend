"""Semantic and contrast checks without changing any theme assignment."""

import pytest

from apps.themes.builtins import BUILTIN_THEMES
from apps.themes.services import validate_theme_configuration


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


def test_admin_hub_is_a_complete_independent_builtin():
    definitions = [item for item in BUILTIN_THEMES if item["slug"] == "admin-hub"]
    assert len(definitions) == 1
    theme = definitions[0]
    assert theme["name"] == "Admin Hub"
    assert theme["supports_dark_mode"] is True
    assert theme["performance_level"] == "light"
    validate_theme_configuration(theme["tokens"], theme["component_styles"])
    assert theme["tokens"]["effects"]["blur"] == "0px"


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
def test_admin_hub_normal_text_meets_wcag_aa(mode, foreground, background):
    theme = next(item for item in BUILTIN_THEMES if item["slug"] == "admin-hub")
    colors = theme["tokens"]["colors"][mode]
    first, second = sorted(
        [luminance(colors[foreground]), luminance(colors[background])]
    )
    assert (second + 0.05) / (first + 0.05) >= 4.5
