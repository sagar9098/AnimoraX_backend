from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403

if SECRET_KEY == "unsafe-development-key-change-before-production":  # noqa: F405
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set in production.")

if not ALLOWED_HOSTS:  # noqa: F405
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must be set in production.")

DEBUG = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", True)  # noqa: F405
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "31536000"))  # noqa: F405
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool(  # noqa: F405
    "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", True
)
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", True)  # noqa: F405
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")  # noqa: F405
    if origin.strip()
]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

if DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":  # noqa: F405
    DATABASES["default"].setdefault("OPTIONS", {})["sslmode"] = os.getenv(  # noqa: F405
        "DB_SSLMODE", "require"
    )

if MEDIA_STORAGE_BACKEND != "custom_http":  # noqa: F405
    raise ImproperlyConfigured(
        "MEDIA_STORAGE_BACKEND must be custom_http in production."
    )
if MEDIA_SCANNER_BACKEND != "custom_http":  # noqa: F405
    raise ImproperlyConfigured(
        "MEDIA_SCANNER_BACKEND must be custom_http in production."
    )
for setting_name in (
    "MEDIA_STORAGE_SIGN_ENDPOINT",
    "MEDIA_STORAGE_DOWNLOAD_ENDPOINT",
    "MEDIA_STORAGE_DELETE_ENDPOINT",
):
    value = globals()[setting_name]
    if not value.startswith("https://"):
        raise ImproperlyConfigured(f"{setting_name} must use HTTPS in production.")
if not MEDIA_SCANNER_ENDPOINT.startswith("https://"):  # noqa: F405
    raise ImproperlyConfigured("MEDIA_SCANNER_ENDPOINT must use HTTPS in production.")
