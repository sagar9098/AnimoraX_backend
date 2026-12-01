from django.utils.html import format_html

FIELDS = (
    "email_logo_url",
    "email_banner_url",
    "email_button_text",
    "email_button_url",
    "email_footer",
    "email_show_branding",
)


def template_presentation(template):
    return {field: getattr(template, field) for field in FIELDS}


def notification_html(notification):
    presentation = notification.context.get(
        "email_presentation"
    ) or template_presentation(notification.template)
    if not any(
        presentation.get(field) for field in FIELDS if field != "email_show_branding"
    ):
        return None
    logo = (
        format_html(
            (
                '<img src="{}" alt="Store logo" width="150" '
                'style="max-width:100%;height:auto;margin-bottom:20px">'
            ),
            presentation["email_logo_url"],
        )
        if presentation.get("email_show_branding", True)
        and presentation.get("email_logo_url", "").startswith("https://")
        else ""
    )
    banner = (
        format_html(
            (
                '<img src="{}" alt="" width="600" '
                'style="max-width:100%;height:auto;margin-bottom:20px">'
            ),
            presentation["email_banner_url"],
        )
        if presentation.get("email_banner_url", "").startswith("https://")
        else ""
    )
    button = (
        format_html(
            (
                '<p><a href="{}" '
                'style="display:inline-block;padding:12px '
                '20px;background:#222;color:#fff;text-decoration:none">'
                "{}</a></p>"
            ),
            presentation["email_button_url"],
            presentation["email_button_text"],
        )
        if presentation.get("email_button_url", "").startswith("https://")
        and presentation.get("email_button_text")
        else ""
    )
    return format_html(
        (
            "<!doctype html><html><body><main "
            'style="font-family:Arial,sans-serif;max-width:600px;ma'
            "rgin:24px "
            'auto;padding:24px;line-height:1.6">{}{}<h1>{}</h1><p '
            'style="white-space:pre-wrap">{}</p>{}<footer>{}</foote'
            "r></main></body></html>"
        ),
        logo,
        banner,
        notification.subject,
        notification.body,
        button,
        presentation.get("email_footer", ""),
    )
