"""Validated visual content shared by the homepage and seller storefronts."""

import re
from urllib.parse import urlsplit

from rest_framework.exceptions import ValidationError


def safe_link(value, *, image=False):
    if not isinstance(value, str) or len(value) > 2000:
        raise ValidationError("Enter a URL or a store path (maximum 2000 characters).")
    if not value:
        return value
    if re.search(r'[\s<>"\\\x00-\x1f]', value):
        raise ValidationError("URLs cannot contain spaces or unsafe characters.")
    if value.startswith("/") and not value.startswith("//"):
        return value
    if not image and re.fullmatch(r"#[\w-]+", value):
        return value
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not parsed.username
        ):
            return value
    except ValueError:
        pass
    raise ValidationError("Use an HTTP(S) URL or a store path starting with /.")


def validate_cards(value, maximum=20):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValidationError(f"Enter a list containing at most {maximum} cards.")
    allowed = {
        "title",
        "name",
        "description",
        "body",
        "image_url",
        "dark_image_url",
        "href",
        "cta_label",
        "eyebrow",
        "id",
    }
    for card in value:
        if not isinstance(card, dict) or set(card) - allowed:
            raise ValidationError("A card contains unsupported fields.")
        for key, content in card.items():
            if not isinstance(content, str) or len(content) > (
                2000 if key in {"image_url", "dark_image_url", "href"} else 500
            ):
                raise ValidationError(f"Invalid card {key}.")
            if key in {"image_url", "dark_image_url", "href"}:
                safe_link(content, image=key != "href")
        if not (card.get("title") or card.get("name")):
            raise ValidationError("Each card needs a title.")
    return value


def validate_composition(value):
    if not isinstance(value, dict):
        raise ValidationError("Enter a configuration object.")
    for key in ("slides", "items", "promotions"):
        if key in value:
            validate_cards(value[key], 100 if key == "items" else 12)
    for key in (
        "image_url",
        "dark_image_url",
        "primary_cta_href",
        "secondary_cta_href",
        "view_all_href",
    ):
        if value.get(key):
            safe_link(value[key], image=key.endswith("image_url"))
    if "additional_images" in value:
        images = value["additional_images"]
        if not isinstance(images, list) or len(images) > 12:
            raise ValidationError("Use at most 12 additional banner images.")
        for image in images:
            safe_link(image, image=True)
    if "slide_interval_seconds" in value and (
        type(value["slide_interval_seconds"]) is not int
        or not 2 <= value["slide_interval_seconds"] <= 30
    ):
        raise ValidationError("Slide interval must be between 2 and 30 seconds.")
    for key in ("autoplay", "show_categories", "enabled"):
        if key in value and not isinstance(value[key], bool):
            raise ValidationError(f"{key} must be true or false.")
    return value
