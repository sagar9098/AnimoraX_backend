from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403

if not env_value("DJANGO_SECRET_KEY") or len(SECRET_KEY) < 50:  # noqa: F405
    raise ImproperlyConfigured(
        "Set DJANGO_SECRET_KEY to a unique random value of at least 50 characters."
    )

if not ALLOWED_HOSTS:  # noqa: F405
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must be set in production.")

DEBUG = env_bool("DJANGO_DEBUG", False)  # noqa: F405
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", True)  # noqa: F405
SECURE_HSTS_SECONDS = int(env_value("DJANGO_SECURE_HSTS_SECONDS", "31536000"))  # noqa: F405
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool(  # noqa: F405
    "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", True
)
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", True)  # noqa: F405
SESSION_COOKIE_SECURE = env_bool("DJANGO_SESSION_COOKIE_SECURE", True)  # noqa: F405
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = env_value("DJANGO_SESSION_COOKIE_SAMESITE") or "Lax"  # noqa: F405
CSRF_COOKIE_SECURE = env_bool("DJANGO_CSRF_COOKIE_SECURE", True)  # noqa: F405
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = env_value("DJANGO_CSRF_COOKIE_SAMESITE") or "Lax"  # noqa: F405
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in env_value("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")  # noqa: F405
    if origin.strip()
]
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if env_bool("DJANGO_TRUST_PROXY_SSL_HEADER", False)  # noqa: F405
    else None
)  # noqa: F405
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# A missing/blank setting must not inherit development's signature-only scanner.
# ClamAV is recommended; "none" is an explicit opt-out, never an outage fallback.
MEDIA_SCANNER_BACKEND = env_value("MEDIA_SCANNER_BACKEND", "clamav")  # noqa: F405

if MEDIA_STORAGE_BACKEND not in {"local", "s3", "cloudinary", "custom_http"}:  # noqa: F405
    raise ImproperlyConfigured("Configure a supported media storage backend.")
if MEDIA_SCANNER_BACKEND not in {"clamav", "custom_http", "none"}:  # noqa: F405
    raise ImproperlyConfigured(
        "Use MEDIA_SCANNER_BACKEND=clamav (recommended), none, or custom_http."
    )
for setting_name in (
    ()
    if MEDIA_STORAGE_BACKEND != "custom_http"  # noqa: F405
    else (  # noqa: F405
        "MEDIA_STORAGE_SIGN_ENDPOINT",
        "MEDIA_STORAGE_DOWNLOAD_ENDPOINT",
        "MEDIA_STORAGE_DELETE_ENDPOINT",
    )
):
    value = globals()[setting_name]
    if not value.startswith("https://"):
        raise ImproperlyConfigured(f"{setting_name} must use HTTPS in production.")
if MEDIA_SCANNER_BACKEND == "custom_http" and not MEDIA_SCANNER_ENDPOINT.startswith(  # noqa: F405
    "https://"
):  # noqa: F405
    raise ImproperlyConfigured("MEDIA_SCANNER_ENDPOINT must use HTTPS in production.")
if MEDIA_STORAGE_BACKEND != "custom_http" and MEDIA_SCANNER_BACKEND not in {  # noqa: F405
    "clamav",
    "none",
}:  # noqa: F405
    raise ImproperlyConfigured(
        "Native media storage supports clamav (recommended) or none."
    )
if MEDIA_STORAGE_BACKEND == "custom_http" and MEDIA_SCANNER_BACKEND == "none":  # noqa: F405
    raise ImproperlyConfigured(
        "The legacy custom_http storage bridge requires remote upload verification. "
        "Use Local, S3 or Cloudinary for MEDIA_SCANNER_BACKEND=none."
    )
