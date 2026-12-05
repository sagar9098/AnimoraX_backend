"""Optional error reporting; credentials and customer request bodies stay local."""

from urllib.parse import urlsplit, urlunsplit


def _safe_url(value):
    if not isinstance(value, str):
        return value
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if parts.port:
            host += f":{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        return "[redacted]"


def scrub_event(event, hint):
    # Exceptions/stack traces remain useful without passwords, JWTs or payment bodies.
    request = event.get("request")
    if request:
        for key in ("data", "cookies", "headers", "query_string", "env"):
            request.pop(key, None)
        request["url"] = _safe_url(request.get("url"))
    event.pop("user", None)
    event.pop("extra", None)
    for breadcrumb in event.get("breadcrumbs", {}).get("values", []):
        breadcrumb.pop("data", None)
    return event


def configure_sentry(dsn, environment, release, traces_sample_rate):
    if not dsn:
        return
    from django.core.exceptions import ImproperlyConfigured

    if not 0 <= traces_sample_rate <= 1:
        raise ImproperlyConfigured("SENTRY_TRACES_SAMPLE_RATE must be between 0 and 1.")
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
    except ImportError as error:
        raise ImproperlyConfigured(
            "Install requirements/base.txt before enabling SENTRY_DSN."
        ) from error
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        integrations=[
            DjangoIntegration(),
            LoggingIntegration(level=None, event_level=40),
        ],
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        traces_sample_rate=traces_sample_rate,
        before_send=scrub_event,
        before_send_transaction=scrub_event,
    )
