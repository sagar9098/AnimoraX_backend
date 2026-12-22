from copy import deepcopy


def deep_merge(base, patch):
    result = deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


BASE_TOKENS = {
    "colors": {
        "light": {
            "brand": "#2563eb",
            "accent": "#f97316",
            "background": "#f8fafc",
            "surface": "#ffffff",
            "surfaceAlt": "#eef2ff",
            "text": "#0f172a",
            "muted": "#475569",
            "border": "#cbd5e1",
            "focus": "#1d4ed8",
            "success": "#15803d",
            "warning": "#b45309",
            "danger": "#b91c1c",
        },
        "dark": {
            "brand": "#60a5fa",
            "accent": "#fb923c",
            "background": "#0f172a",
            "surface": "#172033",
            "surfaceAlt": "#1e293b",
            "text": "#f8fafc",
            "muted": "#cbd5e1",
            "border": "#475569",
            "focus": "#93c5fd",
            "success": "#4ade80",
            "warning": "#fbbf24",
            "danger": "#f87171",
        },
    },
    "typography": {
        "fontBody": "Inter, system-ui, sans-serif",
        "fontDisplay": "Inter, system-ui, sans-serif",
        "weightNormal": 400,
        "weightStrong": 700,
        "scale": 1.2,
    },
    "spacing": {"unit": "4px", "section": "clamp(3rem, 8vw, 7rem)"},
    "radius": {"card": "16px", "button": "12px", "input": "10px"},
    "borders": {"width": "1px", "style": "solid"},
    "shadows": {
        "card": "0 12px 32px rgb(15 23 42 / 0.10)",
        "floating": "0 24px 64px rgb(15 23 42 / 0.18)",
    },
    "effects": {"blur": "0px", "surfaceOpacity": 1, "texture": "none"},
    "motion": {
        "durationFast": "140ms",
        "durationBase": "240ms",
        "durationSlow": "420ms",
        "easing": "cubic-bezier(0.2, 0.8, 0.2, 1)",
    },
    "layout": {
        "container": "1440px",
        "gridGap": "clamp(1rem, 2vw, 1.5rem)",
        "productCardRatio": "4 / 5",
        "density": "comfortable",
    },
    "imagery": {"treatment": "natural", "overlay": "none"},
    "icons": {"treatment": "line", "strokeWidth": 1.75},
}

BASE_COMPONENTS = {
    "button": {"shape": "rounded", "depth": "flat", "labelCase": "none"},
    "input": {"shape": "rounded", "surface": "solid"},
    "productCard": {"layout": "vertical", "media": "contained"},
    "header": {"layout": "marketplace", "surface": "solid"},
    "banner": {"layout": "split", "surface": "brand"},
    "modal": {"surface": "elevated", "entrance": "fade-scale"},
    "drawer": {"surface": "elevated", "entrance": "slide"},
}

BASE_COMPOSITION = {
    "homepage": "editorial-grid",
    "productDetail": "media-and-sticky-purchase",
    "cart": "items-and-sticky-summary",
    "admin": "sidebar-and-data-grid",
    "mobileReadingOrder": "content-first",
}

BASE_FALLBACK = {
    "effects": {"blur": "0px", "surfaceOpacity": 1, "texture": "none"},
    "motion": {
        "durationFast": "0ms",
        "durationBase": "0ms",
        "durationSlow": "0ms",
    },
}


def theme(
    slug,
    name,
    description,
    *,
    token_patch=None,
    component_patch=None,
    composition_patch=None,
    performance="balanced",
    motion="balanced",
):
    return {
        "slug": slug,
        "name": name,
        "description": description,
        "accessibility_status": "passed",
        "performance_level": performance,
        "motion_profile": motion,
        "supports_dark_mode": True,
        "tokens": deep_merge(BASE_TOKENS, token_patch or {}),
        "component_styles": deep_merge(BASE_COMPONENTS, component_patch or {}),
        "composition_rules": deep_merge(BASE_COMPOSITION, composition_patch or {}),
        "fallback_tokens": deepcopy(BASE_FALLBACK),
    }


BUILTIN_THEMES = (
    theme(
        "orbit-desk",
        "Orbit Desk",
        "Admin and seller floating glass workspace with rounded panels and blue accents.",
        token_patch={
            "colors": {
                "light": {
                    "brand": "#075ac2", "accent": "#0a84ff",
                    "background": "#edf2fa", "surface": "#ffffff",
                    "surfaceAlt": "#e5ecf6", "text": "#101b2f",
                    "muted": "#46566e", "border": "#c4cfdf",
                    "focus": "#075ac2",
                },
                "dark": {
                    "brand": "#6cb4ff", "accent": "#0a84ff",
                    "background": "#04070d", "surface": "#161a22",
                    "surfaceAlt": "#202735", "text": "#f2f5fa",
                    "muted": "#b6bfcd", "border": "#3a4352",
                    "focus": "#6cb4ff", "success": "#4fdc78",
                    "warning": "#ffb340", "danger": "#ff6f66",
                },
            },
            "typography": {
                "fontBody": "Urbanist, var(--font-inter), system-ui, sans-serif",
                "fontDisplay": "Urbanist, var(--font-inter), system-ui, sans-serif",
                "weightStrong": 650,
            },
            "radius": {"card": "26px", "button": "999px", "input": "12px"},
            "effects": {"blur": "24px", "surfaceOpacity": 0.86},
            "shadows": {
                "card": "0 1px 2px #00000020, 0 20px 44px -22px #00000060, inset 0 1px 0 #ffffff38",
                "floating": "0 2px 6px #00000030, 0 40px 90px -28px #00000090",
            },
            "motion": {"durationFast": "120ms", "durationBase": "200ms"},
        },
        composition_patch={"allowedScopes": ["admin_panel", "seller_panel"]},
        component_patch={"button": {"shape": "pill", "depth": "soft"}},
        motion="quiet",
    ),
    theme(
        "admin-hub",
        "Admin Hub",
        "Sculpted neutral cards with orange light-mode and purple dark-mode accents.",
        token_patch={
            "colors": {
                "light": {
                    "brand": "#b83e0b",
                    "accent": "#f5651d",
                    "background": "#e9e8e5",
                    "surface": "#f8f8f6",
                    "surfaceAlt": "#e2e1dd",
                    "text": "#20211e",
                    "muted": "#5d5e58",
                    "border": "#cccac3",
                    "focus": "#a63708",
                    "success": "#237342",
                    "warning": "#925800",
                    "danger": "#b42332",
                },
                "dark": {
                    "brand": "#c4b5fd",
                    "accent": "#a78bfa",
                    "background": "#171815",
                    "surface": "#252621",
                    "surfaceAlt": "#30312a",
                    "text": "#f5f4ee",
                    "muted": "#bcbbb2",
                    "border": "#484940",
                    "focus": "#ddd6fe",
                    "success": "#83d8a1",
                    "warning": "#f4c873",
                    "danger": "#ffa1a8",
                },
            },
            "typography": {
                "fontBody": "var(--font-inter), system-ui, sans-serif",
                "fontDisplay": "var(--font-inter), system-ui, sans-serif",
                "weightStrong": 650,
            },
            "radius": {"card": "24px", "button": "999px", "input": "14px"},
            "shadows": {
                "card": (
                    "0 8px 24px rgb(0 0 0 / .08), "
                    "inset 0 1px 0 rgb(255 255 255 / .12)"
                ),
                "floating": "0 20px 56px rgb(0 0 0 / .20)",
            },
            "motion": {"durationFast": "140ms", "durationBase": "220ms"},
        },
        component_patch={"button": {"shape": "pill", "depth": "soft"}},
        performance="light",
        motion="quiet",
    ),
    theme(
        "modern",
        "Modern",
        (
            "Clean neutral surfaces, one confident accent, soft depth, and "
            "balanced light and dark palettes. The recommended default."
        ),
        token_patch={
            "colors": {
                "light": {
                    "brand": "#4f46e5",
                    "accent": "#f59e0b",
                    "background": "#f7f7f9",
                    "surface": "#ffffff",
                    "surfaceAlt": "#f1f1f5",
                    "text": "#111118",
                    "muted": "#5c5c6b",
                    "border": "#e4e4ea",
                    "focus": "#4f46e5",
                    "success": "#15803d",
                    "warning": "#b45309",
                    "danger": "#dc2626",
                },
                "dark": {
                    "brand": "#a5b4fc",
                    "accent": "#fbbf24",
                    "background": "#0b0b10",
                    "surface": "#15151d",
                    "surfaceAlt": "#1e1e28",
                    "text": "#f4f4f7",
                    "muted": "#a3a3b2",
                    "border": "#2a2a36",
                    "focus": "#a5b4fc",
                    "success": "#4ade80",
                    "warning": "#fbbf24",
                    "danger": "#f87171",
                },
            },
            "typography": {
                "fontBody": "var(--font-inter), system-ui, sans-serif",
                "fontDisplay": "var(--font-inter), system-ui, sans-serif",
                "weightStrong": 650,
            },
            "spacing": {"section": "clamp(3rem, 6vw, 5.5rem)"},
            "radius": {"card": "18px", "button": "12px", "input": "12px"},
            "shadows": {
                "card": (
                    "0 1px 2px rgb(17 17 24 / 0.04), 0 4px 18px rgb(17 17 24 / 0.05)"
                ),
                "floating": "0 18px 48px rgb(17 17 24 / 0.14)",
            },
            "motion": {
                "durationFast": "150ms",
                "durationBase": "260ms",
                "durationSlow": "480ms",
                "easing": "cubic-bezier(0.22, 1, 0.36, 1)",
            },
            "layout": {"container": "1280px"},
        },
        component_patch={"header": {"surface": "glass"}},
        composition_patch={"homepage": "modern"},
    ),
    theme(
        "skeuomorphism",
        "Skeuomorphism",
        "Tactile materials, physical controls, texture, and strong depth cues.",
        token_patch={
            "colors": {
                "light": {
                    "brand": "#8a4f2d",
                    "accent": "#b88746",
                    "background": "#eee5d6",
                    "surface": "#f9f2e6",
                },
                "dark": {
                    "brand": "#d6a36a",
                    "accent": "#f0c987",
                    "background": "#211a17",
                    "surface": "#32251f",
                },
            },
            "radius": {"card": "10px", "button": "8px"},
            "shadows": {
                "card": "inset 0 1px #fff8, 0 10px 24px #51341f38",
                "floating": "inset 0 1px #fff8, 0 22px 50px #51341f55",
            },
            "effects": {"texture": "fine-grain"},
            "icons": {"treatment": "detailed", "strokeWidth": 2},
        },
        component_patch={
            "button": {"shape": "bevelled", "depth": "pressed"},
            "input": {"surface": "inset"},
        },
        performance="rich",
    ),
    theme(
        "neomorphism",
        "Neomorphism",
        "Soft extruded controls with restrained low-contrast depth.",
        token_patch={
            "colors": {
                "light": {
                    "brand": "#5268d9",
                    "background": "#e8edf5",
                    "surface": "#e8edf5",
                    "border": "#cbd3df",
                },
                "dark": {
                    "brand": "#91a3ff",
                    "background": "#202733",
                    "surface": "#202733",
                    "border": "#3b4658",
                },
            },
            "radius": {"card": "24px", "button": "16px", "input": "16px"},
            "shadows": {
                "card": "10px 10px 22px #9ca7b766, -10px -10px 22px #ffffffaa",
                "floating": "16px 16px 34px #9ca7b788, -16px -16px 34px #ffffffbb",
            },
        },
        component_patch={
            "button": {"depth": "extruded"},
            "input": {"surface": "inset"},
        },
    ),
    theme(
        "glassmorphism",
        "Glassmorphism",
        "Readable translucent panels with blur, edge highlights, and layered colour.",
        token_patch={
            "colors": {
                "light": {
                    "brand": "#6d28d9",
                    "accent": "#0891b2",
                    "background": "#eef2ff",
                    "surface": "#ffffffcc",
                },
                "dark": {
                    "brand": "#c4b5fd",
                    "accent": "#67e8f9",
                    "background": "#111028",
                    "surface": "#26233dcc",
                },
            },
            "effects": {"blur": "20px", "surfaceOpacity": 0.78},
            "borders": {"width": "1px", "style": "solid-highlight"},
        },
        component_patch={
            "header": {"surface": "glass"},
            "modal": {"surface": "glass"},
            "drawer": {"surface": "glass"},
        },
        performance="rich",
    ),
    theme(
        "claymorphism",
        "Claymorphism",
        "Friendly inflated surfaces, playful colour, and soft inner volume.",
        token_patch={
            "colors": {
                "light": {
                    "brand": "#7c3aed",
                    "accent": "#fb7185",
                    "background": "#fff7ed",
                    "surface": "#ffffff",
                },
                "dark": {
                    "brand": "#c4b5fd",
                    "accent": "#fda4af",
                    "background": "#251d2d",
                    "surface": "#362941",
                },
            },
            "radius": {"card": "30px", "button": "999px", "input": "18px"},
            "shadows": {
                "card": "inset -5px -7px 12px #5b21b622, 0 16px 28px #7c3aed25"
            },
        },
        component_patch={
            "button": {"shape": "pill", "depth": "inflated"},
            "productCard": {"media": "floating"},
        },
        motion="expressive",
    ),
    theme(
        "minimalism",
        "Minimalism",
        "The accessible high-performance default with clear hierarchy and restraint.",
        token_patch={
            "radius": {"card": "8px", "button": "6px", "input": "6px"},
            "shadows": {
                "card": "0 1px 3px rgb(15 23 42 / 0.10)",
                "floating": "0 10px 30px rgb(15 23 42 / 0.14)",
            },
            "layout": {"density": "airy"},
        },
        component_patch={
            "button": {"shape": "compact"},
            "banner": {"surface": "quiet"},
        },
        performance="light",
        motion="quiet",
    ),
    theme(
        "maximalism",
        "Maximalism",
        (
            "Dense editorial composition, expressive typography, and "
            "saturated campaign colour."
        ),
        token_patch={
            "colors": {
                "light": {
                    "brand": "#db2777",
                    "accent": "#facc15",
                    "background": "#fff1f2",
                    "surfaceAlt": "#cffafe",
                },
                "dark": {
                    "brand": "#f472b6",
                    "accent": "#fde047",
                    "background": "#24091a",
                    "surfaceAlt": "#164e63",
                },
            },
            "typography": {
                "fontDisplay": "Arial Black, Inter, sans-serif",
                "scale": 1.333,
            },
            "effects": {"texture": "editorial-pattern"},
            "layout": {"density": "dense"},
        },
        component_patch={
            "banner": {"layout": "layered-collage"},
            "productCard": {"layout": "editorial"},
        },
        composition_patch={"homepage": "layered-editorial"},
        performance="rich",
        motion="expressive",
    ),
    theme(
        "brutalism",
        "Brutalism",
        "Intentional raw geometry, hard borders, direct labels, and high contrast.",
        token_patch={
            "colors": {
                "light": {
                    "brand": "#111111",
                    "accent": "#ff4d00",
                    "background": "#f5f000",
                    "surface": "#ffffff",
                    "border": "#111111",
                },
                "dark": {
                    "brand": "#ffffff",
                    "accent": "#ff6b2b",
                    "background": "#111111",
                    "surface": "#1c1c1c",
                    "border": "#ffffff",
                },
            },
            "typography": {"fontDisplay": "Arial Black, sans-serif"},
            "radius": {"card": "0px", "button": "0px", "input": "0px"},
            "borders": {"width": "3px", "style": "solid"},
            "shadows": {
                "card": "7px 7px 0 currentColor",
                "floating": "12px 12px 0 currentColor",
            },
        },
        component_patch={
            "button": {"shape": "square", "labelCase": "uppercase"},
            "header": {"surface": "outlined"},
        },
    ),
    theme(
        "liquid-glass",
        "Liquid Glass",
        (
            "Fluid translucent surfaces with restrained refraction and "
            "morphing highlights."
        ),
        token_patch={
            "colors": {
                "light": {
                    "brand": "#2563eb",
                    "accent": "#d946ef",
                    "background": "#e0f2fe",
                    "surface": "#ffffffb8",
                },
                "dark": {
                    "brand": "#7dd3fc",
                    "accent": "#e879f9",
                    "background": "#081426",
                    "surface": "#19304db8",
                },
            },
            "radius": {"card": "28px", "button": "999px", "input": "18px"},
            "effects": {"blur": "28px", "surfaceOpacity": 0.7},
        },
        component_patch={
            "button": {"shape": "pill", "depth": "refractive"},
            "modal": {"surface": "liquid-glass"},
        },
        composition_patch={"homepage": "fluid-layers"},
        performance="rich",
        motion="expressive",
    ),
    theme(
        "bento-grid",
        "Bento Grid",
        (
            "Modular tiles with mixed sizes, clear grouping, and stable "
            "mobile reading order."
        ),
        token_patch={
            "colors": {
                "light": {"brand": "#4f46e5", "accent": "#16a34a"},
                "dark": {"brand": "#a5b4fc", "accent": "#4ade80"},
            },
            "radius": {"card": "22px", "button": "10px"},
            "layout": {"gridGap": "12px", "density": "modular"},
        },
        component_patch={
            "productCard": {"layout": "tile", "media": "edge-to-edge"},
            "banner": {"layout": "tile"},
        },
        composition_patch={
            "homepage": "bento-grid",
            "admin": "bento-dashboard",
        },
    ),
    theme(
        "spatial-ui",
        "Spatial UI",
        (
            "Layered depth and perspective with keyboard/touch alternatives "
            "and safe checkout surfaces."
        ),
        token_patch={
            "colors": {
                "light": {
                    "brand": "#0f766e",
                    "accent": "#7c3aed",
                    "background": "#ecfeff",
                },
                "dark": {
                    "brand": "#5eead4",
                    "accent": "#c4b5fd",
                    "background": "#071b24",
                },
            },
            "shadows": {
                "card": "0 20px 40px rgb(8 47 73 / 0.16)",
                "floating": "0 36px 90px rgb(8 47 73 / 0.28)",
            },
        },
        component_patch={
            "productCard": {"media": "depth-layer"},
            "modal": {"entrance": "depth-fade"},
        },
        composition_patch={
            "homepage": "depth-stages",
            "productDetail": "safe-flat-commerce-with-depth-media",
        },
        performance="rich",
        motion="spatial",
    ),
)
