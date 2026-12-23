import os
import re
import secrets
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from config.version import VERSION as RELEASE_VERSION

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")


def env_value(name, default=""):
    value = os.getenv(name)
    return value if value is not None and value.strip() else default


def env_bool(name, default=False):
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


SECRET_KEY = env_value("DJANGO_SECRET_KEY") or secrets.token_urlsafe(64)
DEBUG = env_bool("DJANGO_DEBUG", False)
READ_ONLY_DEMO = env_bool("READ_ONLY_DEMO", env_bool("read_only_demo", False))
API_TOKEN_BUCKET_ENABLED = env_bool("API_TOKEN_BUCKET_ENABLED", True)
API_TOKEN_BUCKET_CAPACITY = int(env_value("API_TOKEN_BUCKET_CAPACITY", "60"))
API_TOKEN_BUCKET_REFILL_PER_SECOND = float(
    env_value("API_TOKEN_BUCKET_REFILL_PER_SECOND", "1")
)
API_TRUSTED_PROXY_CIDRS = tuple(
    value.strip()
    for value in env_value("API_TRUSTED_PROXY_CIDRS").split(",")
    if value.strip()
)
ALLOWED_HOSTS = [
    host.strip()
    for host in env_value("DJANGO_ALLOWED_HOSTS", "").split(",")
    if host.strip()
]
# Render supplies this hostname through deployment-owned environment variables.
# Add that exact service host, never a wildcard or a browser-provided Host value.
_render_hostname = env_value("RENDER_EXTERNAL_HOSTNAME").strip().lower()
if (
    env_bool("RENDER", False)
    and re.fullmatch(
        r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com", _render_hostname
    )
    and _render_hostname not in ALLOWED_HOSTS
):
    ALLOWED_HOSTS.append(_render_hostname)
CORS_ALLOWED_ORIGINS = tuple(
    value.strip().rstrip("/")
    for value in env_value("CORS_ALLOWED_ORIGINS").split(",")
    if value.strip()
)
CORS_ALLOW_CREDENTIALS = env_bool("CORS_ALLOW_CREDENTIALS", False)
CORS_ALLOW_METHODS = tuple(
    value.strip().upper()
    for value in env_value(
        "CORS_ALLOW_METHODS", "GET,POST,PUT,PATCH,DELETE,OPTIONS"
    ).split(",")
    if value.strip()
)
CORS_ALLOW_HEADERS = tuple(
    value.strip().lower()
    for value in env_value(
        "CORS_ALLOW_HEADERS",
        "authorization,content-type,x-cart-token,x-request-id,x-csrftoken",
    ).split(",")
    if value.strip()
)
CSRF_TRUSTED_ORIGINS = [
    value.strip().rstrip("/")
    for value in env_value("DJANGO_CSRF_TRUSTED_ORIGINS").split(",")
    if value.strip()
]
SESSION_COOKIE_SECURE = env_bool("DJANGO_SESSION_COOKIE_SECURE", False)
CSRF_COOKIE_SECURE = env_bool("DJANGO_CSRF_COOKIE_SECURE", False)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = env_value("DJANGO_SESSION_COOKIE_SAMESITE", "Lax")
CSRF_COOKIE_SAMESITE = env_value("DJANGO_CSRF_COOKIE_SAMESITE", "Lax")
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", False)
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if env_bool("DJANGO_TRUST_PROXY_SSL_HEADER", False)
    else None
)

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS = [
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "rest_framework",
    "rest_framework_simplejwt",
    "drf_spectacular",
]

LOCAL_APPS = [
    "apps.accounts.apps.AccountsConfig",
    "apps.catalogue.apps.CatalogueConfig",
    "apps.common.apps.CommonConfig",
    "apps.products.apps.ProductsConfig",
    "apps.inventory.apps.InventoryConfig",
    "apps.storefront.apps.StorefrontConfig",
    "apps.marketplace.apps.MarketplaceConfig",
    "apps.promotions.apps.PromotionsConfig",
    "apps.carts.apps.CartsConfig",
    "apps.shipping.apps.ShippingConfig",
    "apps.checkout.apps.CheckoutConfig",
    "apps.orders.apps.OrdersConfig",
    "apps.payments.apps.PaymentsConfig",
    "apps.returns.apps.ReturnsConfig",
    "apps.engagement.apps.EngagementConfig",
    "apps.finance.apps.FinanceConfig",
    "apps.licensing.apps.LicensingConfig",
    "apps.installation.apps.InstallationConfig",
    "apps.billing.apps.BillingConfig",
    "apps.themes.apps.ThemesConfig",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.common.cors.ConfiguredCORSMiddleware",
    "apps.common.request_policy.ReadOnlyDemoMiddleware",
    "apps.common.request_policy.TokenBucketMiddleware",
    "apps.common.query_validation.QueryValidationMiddleware",
    "apps.common.request_context.RequestIdMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Licence enforcement for buyer installations. Do not remove; see
    # apps/installation/enforcement.py.
    "apps.installation.enforcement.LicenceEnforcementMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


def database_config():
    engines = {
        "mysql": "config.db.backends.mysql",
        "django.db.backends.mysql": "config.db.backends.mysql",
        "config.db.backends.mysql": "config.db.backends.mysql",
        "postgres": "django.db.backends.postgresql",
        "postgresql": "django.db.backends.postgresql",
        "django.db.backends.postgresql": "django.db.backends.postgresql",
    }
    url = env_value("DATABASE_URL").strip()
    if url:
        try:
            configuration = dj_database_url.parse(
                url, conn_max_age=60, conn_health_checks=True
            )
        except (ValueError, TypeError):
            raise ImproperlyConfigured(
                "DATABASE_URL must be a valid MySQL or PostgreSQL URL."
            ) from None
        engine = engines.get(configuration.get("ENGINE"))
    else:
        engine = engines.get(
            env_value("DB_ENGINE", "django.db.backends.mysql").strip().lower()
        )
        configuration = {
            "NAME": env_value("DB_NAME", ""),
            "USER": env_value("DB_USER", ""),
            "PASSWORD": env_value("DB_PASSWORD", ""),
            "HOST": env_value("DB_HOST", ""),
            "PORT": env_value(
                "DB_PORT",
                "5432" if engine == "django.db.backends.postgresql" else "3306",
            ),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    if engine is None:
        raise ImproperlyConfigured(
            "Choose MySQL or PostgreSQL using DB_ENGINE or DATABASE_URL."
        )
    configuration["ENGINE"] = engine
    options = configuration.setdefault("OPTIONS", {})
    if engine == "config.db.backends.mysql":
        options.update(
            {
                "charset": "utf8mb4",
                "isolation_level": "read committed",
                "init_command": (
                    "SET sql_mode='STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,"
                    "NO_ENGINE_SUBSTITUTION,ONLY_FULL_GROUP_BY', "
                    "default_storage_engine=INNODB"
                ),
            }
        )
    else:
        sslmode = options.get("sslmode") or env_value("DB_SSLMODE").strip()
        if sslmode:
            if sslmode not in {
                "disable",
                "allow",
                "prefer",
                "require",
                "verify-ca",
                "verify-full",
            }:
                raise ImproperlyConfigured(
                    "DB_SSLMODE must be a valid PostgreSQL TLS mode."
                )
            options["sslmode"] = sslmode
    return configuration


DATABASES = {"default": database_config()}

REDIS_URL = env_value("REDIS_URL", "")
REDIS_SOCKET_CONNECT_TIMEOUT = float(env_value("REDIS_SOCKET_CONNECT_TIMEOUT", "0.5"))
REDIS_SOCKET_TIMEOUT = float(env_value("REDIS_SOCKET_TIMEOUT", "1"))
REDIS_RETRY_SECONDS = float(env_value("REDIS_RETRY_SECONDS", "10"))
API_CACHE_DB_FALLBACK = env_bool("API_CACHE_DB_FALLBACK", True)
API_CACHE_FALLBACK_TTL = float(env_value("API_CACHE_FALLBACK_TTL", "5"))
API_CACHE_ENABLED = env_bool("API_CACHE_ENABLED", True)
API_CACHE_WAIT_SECONDS = float(env_value("API_CACHE_WAIT_SECONDS", "3"))
API_CACHE_LOCK_SECONDS = float(env_value("API_CACHE_LOCK_SECONDS", "30"))
CACHES = {
    "default": (
        {
            "BACKEND": "apps.common.resilient_cache.ResilientRedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "SOCKET_CONNECT_TIMEOUT": REDIS_SOCKET_CONNECT_TIMEOUT,
                "SOCKET_TIMEOUT": REDIS_SOCKET_TIMEOUT,
                "IGNORE_EXCEPTIONS": False,
            },
            "KEY_PREFIX": env_value("CACHE_KEY_PREFIX", "animorax"),
            "TIMEOUT": int(env_value("CACHE_DEFAULT_TIMEOUT", "300")),
        }
        if REDIS_URL
        else {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "animorax-local-cache",
            "TIMEOUT": 300,
        }
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
PRIVATE_MEDIA_ROOT = Path(
    env_value("PRIVATE_MEDIA_ROOT") or str(BASE_DIR / "private_media")
)
INSTALLATION_STATE_DIR = Path(
    env_value("INSTALLATION_STATE_DIR") or str(BASE_DIR / ".installation")
)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

REST_FRAMEWORK = {
    "DEFAULT_PARSER_CLASSES": [
        "apps.common.parsers.StrictJSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    "EXCEPTION_HANDLER": "apps.common.exceptions.api_exception_handler",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.accounts.authentication.ScopedJWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
    ],
    "DEFAULT_PAGINATION_CLASS": ("rest_framework.pagination.PageNumberPagination"),
    "PAGE_SIZE": 20,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "apps.common.throttling.EndpointAnonRateThrottle",
        "apps.common.throttling.EndpointUserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env_value("API_ANON_THROTTLE_RATE", "120/min"),
        "user": env_value("API_USER_THROTTLE_RATE", "1200/min"),
        "admin_password": "10/hour",
        "licence_activate": env_value("LICENCE_ACTIVATE_THROTTLE_RATE", "10/hour"),
        "licence_validate": env_value("LICENCE_VALIDATE_THROTTLE_RATE", "60/hour"),
        "media_intent": env_value("MEDIA_INTENT_THROTTLE_RATE", "30/min"),
        "media_upload": env_value("MEDIA_UPLOAD_THROTTLE_RATE", "60/min"),
        "database_management": "12/hour",
        "installation": "30/min",
        "installation_complete": "5/hour",
    },
}

DATA_UPLOAD_MAX_MEMORY_SIZE = int(
    env_value("DATA_UPLOAD_MAX_MEMORY_SIZE", str(10 * 1024 * 1024))
)
FILE_UPLOAD_MAX_MEMORY_SIZE = int(
    env_value("FILE_UPLOAD_MAX_MEMORY_SIZE", str(5 * 1024 * 1024))
)
MAX_UPLOAD_SIZE = int(env_value("MAX_UPLOAD_SIZE", str(10 * 1024 * 1024)))
PUBLIC_CACHE_TIMEOUT = int(env_value("PUBLIC_CACHE_TIMEOUT", "300"))
HOMEPAGE_CACHE_TIMEOUT = int(env_value("HOMEPAGE_CACHE_TIMEOUT", "60"))
ALLOWED_UPLOAD_CONTENT_TYPES = tuple(
    value.strip()
    for value in env_value(
        "ALLOWED_UPLOAD_CONTENT_TYPES",
        "image/jpeg,image/png,image/webp,application/pdf,application/zip",
    ).split(",")
    if value.strip()
)

SIMPLE_JWT = {
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": False,
    "CHECK_REVOKE_TOKEN": True,
}

OTP_LENGTH = 6
OTP_EXPIRY_SECONDS = 300
OTP_RESEND_DELAY_SECONDS = 60
OTP_SENDS_PER_NUMBER_PER_HOUR = 5
OTP_SENDS_PER_IP_PER_HOUR = 20
OTP_MAX_VERIFICATION_ATTEMPTS = 5
OTP_REGISTRATION_VERIFICATION_MAX_AGE_SECONDS = 600
OTP_PASSWORD_RESET_VERIFICATION_MAX_AGE_SECONDS = 600
PRODUCT_MAX_GENERATED_VARIANTS = 100
CHECKOUT_QUOTE_TTL_MINUTES = 10
ORDER_RESERVATION_EXPIRY_MINUTES = 30
PAYMENT_REQUEST_TIMEOUT_SECONDS = 10
# Marketplace installations are always licence clients. Author hosting is separate.
LICENSE_SERVER_ROLE = "customer"
APP_VERSION = RELEASE_VERSION
# Name printed on invoices as the marketplace ("Sold by X via ...").
INVOICE_MARKETPLACE_NAME = env_value("INVOICE_MARKETPLACE_NAME", "AnimoraX")
# Public storefront origin used for links in emails, sitemaps, and SEO.
PUBLIC_SITE_URL = env_value("PUBLIC_SITE_URL", "")
# Buyer installations call the independent author's API, never the owner portal.
LICENSE_SERVER_URL = env_value(
    "LICENSE_SERVER_URL",
    "https://licence.indorefreelancer.in/api/v1/licences",
)
LICENSE_PRODUCT_CODE = env_value("LICENSE_PRODUCT_CODE", "animorax")
LICENSE_CLIENT_TIMEOUT_SECONDS = int(env_value("LICENSE_CLIENT_TIMEOUT_SECONDS", "8"))
LICENSE_CLIENT_REFRESH_SECONDS = int(
    env_value("LICENSE_CLIENT_REFRESH_SECONDS", "43200")
)
LICENSE_VERIFIER_MODE = env_value("LICENSE_VERIFIER_MODE", "envato")
ENVATO_API_URL = env_value(
    "ENVATO_API_URL", "https://api.envato.com/v3/market/author/sale"
)
ENVATO_AUTHOR_TOKEN = env_value("ENVATO_AUTHOR_TOKEN", "")
LICENSE_PURCHASE_ENCRYPTION_KEY = env_value("LICENSE_PURCHASE_ENCRYPTION_KEY", "")
# Stable HMAC key for purchase-code lookups (author server). Falls back to
# DJANGO_SECRET_KEY for existing deployments; set it before rotating that key.
LICENSE_PURCHASE_HASH_KEY = env_value("LICENSE_PURCHASE_HASH_KEY", "")
# Re-check support expiry with Envato at most this often during update checks.
LICENSE_SUPPORT_REFRESH_SECONDS = int(
    env_value("LICENSE_SUPPORT_REFRESH_SECONDS", "3600")
)
LICENSE_ED25519_PRIVATE_KEY = env_value("LICENSE_ED25519_PRIVATE_KEY", "")
LICENSE_ED25519_PUBLIC_KEY = env_value("LICENSE_ED25519_PUBLIC_KEY", "")
LICENSE_ISSUER = env_value("LICENSE_ISSUER", "animorax-author")
LICENSE_VALIDATION_INTERVAL_SECONDS = int(
    env_value("LICENSE_VALIDATION_INTERVAL_SECONDS", "86400")
)
LICENSE_GRACE_PERIOD_SECONDS = int(env_value("LICENSE_GRACE_PERIOD_SECONDS", "604800"))
LICENSE_UPDATE_URL_TTL_SECONDS = int(env_value("LICENSE_UPDATE_URL_TTL_SECONDS", "300"))
THEME_CACHE_TIMEOUT = int(env_value("THEME_CACHE_TIMEOUT", "300"))
THEME_PREVIEW_TTL_SECONDS = int(env_value("THEME_PREVIEW_TTL_SECONDS", "3600"))
NOTIFICATION_DELIVERY_TIMEOUT_SECONDS = int(
    env_value("NOTIFICATION_DELIVERY_TIMEOUT_SECONDS", "10")
)
NOTIFICATION_PROCESSING_LEASE_SECONDS = int(
    env_value("NOTIFICATION_PROCESSING_LEASE_SECONDS", "300")
)
NOTIFICATION_MAX_ATTEMPTS = int(env_value("NOTIFICATION_MAX_ATTEMPTS", "3"))
NOTIFICATION_SMS_ENDPOINT = env_value("NOTIFICATION_SMS_ENDPOINT", "")
NOTIFICATION_WHATSAPP_ENDPOINT = env_value("NOTIFICATION_WHATSAPP_ENDPOINT", "")
WHATSAPP_PROVIDER = env_value("WHATSAPP_PROVIDER", "bridge")
WHATSAPP_PHONE_NUMBER_ID = env_value("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_GRAPH_VERSION = env_value("WHATSAPP_GRAPH_VERSION", "v27.0")
WHATSAPP_TEMPLATES_JSON = env_value("WHATSAPP_TEMPLATES_JSON", "{}")
NOTIFICATION_WHATSAPP_TOKEN_ENV_VAR = env_value(
    "NOTIFICATION_WHATSAPP_TOKEN_ENV_VAR", "NOTIFICATION_WHATSAPP_TOKEN"
)
NOTIFICATION_SMS_TOKEN_ENV_VAR = env_value(
    "NOTIFICATION_SMS_TOKEN_ENV_VAR", "NOTIFICATION_SMS_TOKEN"
)
NOTIFICATION_PUSH_ENDPOINT = env_value("NOTIFICATION_PUSH_ENDPOINT", "")
NOTIFICATION_PUSH_TOKEN_ENV_VAR = env_value(
    "NOTIFICATION_PUSH_TOKEN_ENV_VAR", "NOTIFICATION_PUSH_TOKEN"
)
EMAIL_BACKEND = env_value(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = env_value("EMAIL_HOST", "localhost")
EMAIL_PORT = int(env_value("EMAIL_PORT", "25"))
EMAIL_HOST_USER = env_value("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env_value("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
DEFAULT_FROM_EMAIL = env_value("DEFAULT_FROM_EMAIL", "no-reply@animorax.local")

# Applied to newly created shipments; existing shipments retain their policy.
DELIVERY_VERIFICATION_REQUIRED = env_bool("DELIVERY_VERIFICATION_REQUIRED", True)
MEDIA_STORAGE_BACKEND = env_value("MEDIA_STORAGE_BACKEND", "local")
MEDIA_STORAGE_ENCRYPTION_KEY = env_value("MEDIA_STORAGE_ENCRYPTION_KEY", "")
DATABASE_BACKUP_ROOT = Path(
    env_value("DATABASE_BACKUP_ROOT", str(BASE_DIR / "private_backups"))
)
DATABASE_BACKUP_SIGNING_KEY = env_value("DATABASE_BACKUP_SIGNING_KEY", "")
DATABASE_BACKUP_MAX_BYTES = int(
    env_value("DATABASE_BACKUP_MAX_BYTES", str(128 * 1024 * 1024))
)
DATABASE_BACKUP_TIMEOUT_SECONDS = int(
    env_value("DATABASE_BACKUP_TIMEOUT_SECONDS", "300")
)
MEDIA_STORAGE_SIGN_ENDPOINT = env_value("MEDIA_STORAGE_SIGN_ENDPOINT", "")
MEDIA_STORAGE_DOWNLOAD_ENDPOINT = env_value("MEDIA_STORAGE_DOWNLOAD_ENDPOINT", "")
MEDIA_STORAGE_DELETE_ENDPOINT = env_value("MEDIA_STORAGE_DELETE_ENDPOINT", "")
MEDIA_STORAGE_TOKEN_ENV_VAR = env_value(
    "MEDIA_STORAGE_TOKEN_ENV_VAR", "MEDIA_STORAGE_TOKEN"
)
MEDIA_SCANNER_BACKEND = env_value("MEDIA_SCANNER_BACKEND", "signature")
MEDIA_SCANNER_ENDPOINT = env_value("MEDIA_SCANNER_ENDPOINT", "")
MEDIA_SCANNER_TOKEN_ENV_VAR = env_value(
    "MEDIA_SCANNER_TOKEN_ENV_VAR", "MEDIA_SCANNER_TOKEN"
)
MEDIA_UPLOAD_TTL_SECONDS = int(env_value("MEDIA_UPLOAD_TTL_SECONDS", "900"))
MEDIA_DOWNLOAD_TTL_SECONDS = int(env_value("MEDIA_DOWNLOAD_TTL_SECONDS", "300"))
MEDIA_PROVIDER_TIMEOUT_SECONDS = int(env_value("MEDIA_PROVIDER_TIMEOUT_SECONDS", "15"))
MEDIA_UNCLAIMED_RETENTION_SECONDS = int(
    env_value("MEDIA_UNCLAIMED_RETENTION_SECONDS", "86400")
)
CLAMAV_HOST = env_value("CLAMAV_HOST", "127.0.0.1")
CLAMAV_PORT = int(env_value("CLAMAV_PORT", "3310"))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "operational": {
            "format": (
                "{asctime} {levelname} {name} request_id={request_id} "
                "process={process:d} "
                "thread={thread:d} {message}"
            ),
            "style": "{",
        }
    },
    "filters": {
        "request_id": {
            "()": "apps.common.request_context.RequestIdFilter",
        }
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "operational",
            "filters": ["request_id"],
        }
    },
    "root": {"handlers": ["console"], "level": env_value("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.security": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}

LOG_FILE = Path(
    env_value("LOG_FILE", str(BASE_DIR / "logs" / "animorax.log"))
).expanduser()
LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
LOGGING["handlers"]["file"] = {
    "class": "logging.handlers.RotatingFileHandler",
    "filename": str(LOG_FILE),
    "maxBytes": int(env_value("LOG_FILE_MAX_BYTES", "10485760")),
    "backupCount": int(env_value("LOG_FILE_BACKUP_COUNT", "5")),
    "encoding": "utf-8",
    "delay": True,
    "level": env_value("LOG_FILE_LEVEL", "ERROR"),
    "formatter": "operational",
    "filters": ["request_id"],
}
LOGGING["root"]["handlers"].append("file")
for _logger in LOGGING["loggers"].values():
    _logger["handlers"].append("file")

SENTRY_DSN = env_value("SENTRY_DSN")
SENTRY_ENVIRONMENT = env_value("SENTRY_ENVIRONMENT", "production")
SENTRY_RELEASE = env_value("SENTRY_RELEASE")
SENTRY_TRACES_SAMPLE_RATE = float(env_value("SENTRY_TRACES_SAMPLE_RATE", "0"))
from apps.common.observability import configure_sentry  # noqa: E402

configure_sentry(
    SENTRY_DSN, SENTRY_ENVIRONMENT, SENTRY_RELEASE, SENTRY_TRACES_SAMPLE_RATE
)

SPECTACULAR_SETTINGS = {
    "TITLE": "AnimoraX API",
    "DESCRIPTION": "API for the AnimoraX multi-vendor marketplace.",
    "VERSION": "1.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["apps.accounts.permissions.IsUnrestrictedAdmin"],
    "ENUM_NAME_OVERRIDES": {
        "ProductStatusEnum": "apps.products.models.PRODUCT_STATUS_CHOICES",
        "OrderStatusEnum": "apps.orders.models.ORDER_STATUS_CHOICES",
        "ShipmentStatusEnum": "apps.shipping.models.SHIPMENT_STATUS_CHOICES",
        "ReturnRequestStatusEnum": "apps.returns.models.RETURN_STATUS_CHOICES",
        "ReviewModerationStatusEnum": (
            "apps.engagement.models.MODERATION_STATUS_CHOICES"
        ),
        "NotificationStatusEnum": "apps.engagement.models.NOTIFICATION_STATUS_CHOICES",
        "SupportTicketStatusEnum": (
            "apps.engagement.models.SUPPORT_TICKET_STATUS_CHOICES"
        ),
        "SettlementStatusEnum": "apps.finance.models.SETTLEMENT_STATUS_CHOICES",
        "ThemeVersionStateEnum": ("apps.themes.models.THEME_VERSION_STATE_CHOICES"),
        "ThemeAssignmentStateEnum": (
            "apps.themes.models.THEME_ASSIGNMENT_STATE_CHOICES"
        ),
    },
}
