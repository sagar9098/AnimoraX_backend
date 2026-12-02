import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


SECRET_KEY = os.getenv(
    "DJANGO_SECRET_KEY",
    "unsafe-development-key-change-before-production",
)
DEBUG = False
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "").split(",")
    if host.strip()
]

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
    engine = os.getenv("DB_ENGINE", "django.db.backends.mysql")
    if engine not in {"django.db.backends.mysql", "config.db.backends.mysql"}:
        from django.core.exceptions import ImproperlyConfigured

        raise ImproperlyConfigured("This installation requires MySQL.")

    configuration = {
        "ENGINE": engine,
        "NAME": os.getenv("DB_NAME", ""),
        "USER": os.getenv("DB_USER", ""),
        "PASSWORD": os.getenv("DB_PASSWORD", ""),
        "HOST": os.getenv("DB_HOST", ""),
        "PORT": os.getenv("DB_PORT", ""),
        "CONN_MAX_AGE": 60,
    }
    if engine in {"django.db.backends.mysql", "config.db.backends.mysql"}:
        configuration["ENGINE"] = "config.db.backends.mysql"
        configuration["PORT"] = os.getenv("DB_PORT", "3306")
        configuration["OPTIONS"] = {
            "charset": "utf8mb4",
            "isolation_level": "read committed",
            "init_command": (
                "SET sql_mode='STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,"
                "NO_ENGINE_SUBSTITUTION,ONLY_FULL_GROUP_BY', "
                "default_storage_engine=INNODB"
            ),
        }
    return configuration


DATABASES = {"default": database_config()}

REDIS_URL = os.getenv("REDIS_URL", "")
API_CACHE_ENABLED = env_bool("API_CACHE_ENABLED", True)
API_CACHE_WAIT_SECONDS = float(os.getenv("API_CACHE_WAIT_SECONDS", "3"))
API_CACHE_LOCK_SECONDS = float(os.getenv("API_CACHE_LOCK_SECONDS", "30"))
CACHES = {
    "default": (
        {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "SOCKET_CONNECT_TIMEOUT": 2,
                "SOCKET_TIMEOUT": 3,
                "IGNORE_EXCEPTIONS": False,
            },
            "KEY_PREFIX": os.getenv("CACHE_KEY_PREFIX", "animorax"),
            "TIMEOUT": int(os.getenv("CACHE_DEFAULT_TIMEOUT", "300")),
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
    os.getenv("PRIVATE_MEDIA_ROOT") or str(BASE_DIR / "private_media")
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
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.getenv("API_ANON_THROTTLE_RATE", "120/min"),
        "user": os.getenv("API_USER_THROTTLE_RATE", "1200/min"),
        "admin_password": "10/hour",
        "licence_activate": os.getenv("LICENCE_ACTIVATE_THROTTLE_RATE", "10/hour"),
        "licence_validate": os.getenv("LICENCE_VALIDATE_THROTTLE_RATE", "60/hour"),
        "media_intent": os.getenv("MEDIA_INTENT_THROTTLE_RATE", "30/min"),
        "media_upload": os.getenv("MEDIA_UPLOAD_THROTTLE_RATE", "60/min"),
    },
}

DATA_UPLOAD_MAX_MEMORY_SIZE = int(
    os.getenv("DATA_UPLOAD_MAX_MEMORY_SIZE", str(10 * 1024 * 1024))
)
FILE_UPLOAD_MAX_MEMORY_SIZE = int(
    os.getenv("FILE_UPLOAD_MAX_MEMORY_SIZE", str(5 * 1024 * 1024))
)
MAX_UPLOAD_SIZE = int(os.getenv("MAX_UPLOAD_SIZE", str(10 * 1024 * 1024)))
PUBLIC_CACHE_TIMEOUT = int(os.getenv("PUBLIC_CACHE_TIMEOUT", "300"))
HOMEPAGE_CACHE_TIMEOUT = int(os.getenv("HOMEPAGE_CACHE_TIMEOUT", "60"))
ALLOWED_UPLOAD_CONTENT_TYPES = tuple(
    value.strip()
    for value in os.getenv(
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
LICENSE_SERVER_ROLE = os.getenv("LICENSE_SERVER_ROLE", "customer")
ANIMORAX_VERSION = os.getenv("ANIMORAX_VERSION", "1.1.0")
# Name printed on invoices as the marketplace ("Sold by X via ...").
INVOICE_MARKETPLACE_NAME = os.getenv("INVOICE_MARKETPLACE_NAME", "AnimoraX")
# Public storefront origin used for links in emails, sitemaps, and SEO.
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "")
# Buyer installations: the author's licence API base, e.g.
# https://licence.example.com/api/v1/licences
LICENSE_SERVER_URL = os.getenv("LICENSE_SERVER_URL", "")
LICENSE_PRODUCT_CODE = os.getenv("LICENSE_PRODUCT_CODE", "animorax")
LICENSE_CLIENT_TIMEOUT_SECONDS = int(os.getenv("LICENSE_CLIENT_TIMEOUT_SECONDS", "8"))
LICENSE_CLIENT_REFRESH_SECONDS = int(
    os.getenv("LICENSE_CLIENT_REFRESH_SECONDS", "43200")
)
LICENSE_VERIFIER_MODE = os.getenv("LICENSE_VERIFIER_MODE", "envato")
ENVATO_API_URL = os.getenv(
    "ENVATO_API_URL", "https://api.envato.com/v3/market/author/sale"
)
ENVATO_AUTHOR_TOKEN = os.getenv("ENVATO_AUTHOR_TOKEN", "")
LICENSE_PURCHASE_ENCRYPTION_KEY = os.getenv("LICENSE_PURCHASE_ENCRYPTION_KEY", "")
# Stable HMAC key for purchase-code lookups (author server). Falls back to
# DJANGO_SECRET_KEY for existing deployments; set it before rotating that key.
LICENSE_PURCHASE_HASH_KEY = os.getenv("LICENSE_PURCHASE_HASH_KEY", "")
# Re-check support expiry with Envato at most this often during update checks.
LICENSE_SUPPORT_REFRESH_SECONDS = int(
    os.getenv("LICENSE_SUPPORT_REFRESH_SECONDS", "3600")
)
LICENSE_ED25519_PRIVATE_KEY = os.getenv("LICENSE_ED25519_PRIVATE_KEY", "")
LICENSE_ED25519_PUBLIC_KEY = os.getenv("LICENSE_ED25519_PUBLIC_KEY", "")
LICENSE_ISSUER = os.getenv("LICENSE_ISSUER", "animorax-author")
LICENSE_VALIDATION_INTERVAL_SECONDS = int(
    os.getenv("LICENSE_VALIDATION_INTERVAL_SECONDS", "86400")
)
LICENSE_GRACE_PERIOD_SECONDS = int(os.getenv("LICENSE_GRACE_PERIOD_SECONDS", "604800"))
LICENSE_UPDATE_URL_TTL_SECONDS = int(os.getenv("LICENSE_UPDATE_URL_TTL_SECONDS", "300"))
THEME_CACHE_TIMEOUT = int(os.getenv("THEME_CACHE_TIMEOUT", "300"))
THEME_PREVIEW_TTL_SECONDS = int(os.getenv("THEME_PREVIEW_TTL_SECONDS", "3600"))
NOTIFICATION_DELIVERY_TIMEOUT_SECONDS = int(
    os.getenv("NOTIFICATION_DELIVERY_TIMEOUT_SECONDS", "10")
)
NOTIFICATION_PROCESSING_LEASE_SECONDS = int(
    os.getenv("NOTIFICATION_PROCESSING_LEASE_SECONDS", "300")
)
NOTIFICATION_MAX_ATTEMPTS = int(os.getenv("NOTIFICATION_MAX_ATTEMPTS", "3"))
NOTIFICATION_SMS_ENDPOINT = os.getenv("NOTIFICATION_SMS_ENDPOINT", "")
NOTIFICATION_SMS_TOKEN_ENV_VAR = os.getenv(
    "NOTIFICATION_SMS_TOKEN_ENV_VAR", "NOTIFICATION_SMS_TOKEN"
)
NOTIFICATION_PUSH_ENDPOINT = os.getenv("NOTIFICATION_PUSH_ENDPOINT", "")
NOTIFICATION_PUSH_TOKEN_ENV_VAR = os.getenv(
    "NOTIFICATION_PUSH_TOKEN_ENV_VAR", "NOTIFICATION_PUSH_TOKEN"
)
EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "no-reply@animorax.local")

# Applied to newly created shipments; existing shipments retain their policy.
DELIVERY_VERIFICATION_REQUIRED = env_bool("DELIVERY_VERIFICATION_REQUIRED", True)
MEDIA_STORAGE_BACKEND = os.getenv("MEDIA_STORAGE_BACKEND", "local")
MEDIA_STORAGE_SIGN_ENDPOINT = os.getenv("MEDIA_STORAGE_SIGN_ENDPOINT", "")
MEDIA_STORAGE_DOWNLOAD_ENDPOINT = os.getenv("MEDIA_STORAGE_DOWNLOAD_ENDPOINT", "")
MEDIA_STORAGE_DELETE_ENDPOINT = os.getenv("MEDIA_STORAGE_DELETE_ENDPOINT", "")
MEDIA_STORAGE_TOKEN_ENV_VAR = os.getenv(
    "MEDIA_STORAGE_TOKEN_ENV_VAR", "MEDIA_STORAGE_TOKEN"
)
MEDIA_SCANNER_BACKEND = os.getenv("MEDIA_SCANNER_BACKEND", "signature")
MEDIA_SCANNER_ENDPOINT = os.getenv("MEDIA_SCANNER_ENDPOINT", "")
MEDIA_SCANNER_TOKEN_ENV_VAR = os.getenv(
    "MEDIA_SCANNER_TOKEN_ENV_VAR", "MEDIA_SCANNER_TOKEN"
)
MEDIA_UPLOAD_TTL_SECONDS = int(os.getenv("MEDIA_UPLOAD_TTL_SECONDS", "900"))
MEDIA_DOWNLOAD_TTL_SECONDS = int(os.getenv("MEDIA_DOWNLOAD_TTL_SECONDS", "300"))
MEDIA_PROVIDER_TIMEOUT_SECONDS = int(os.getenv("MEDIA_PROVIDER_TIMEOUT_SECONDS", "15"))
MEDIA_UNCLAIMED_RETENTION_SECONDS = int(
    os.getenv("MEDIA_UNCLAIMED_RETENTION_SECONDS", "86400")
)
CLAMAV_HOST = os.getenv("CLAMAV_HOST", "127.0.0.1")
CLAMAV_PORT = int(os.getenv("CLAMAV_PORT", "3310"))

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
    "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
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

if LICENSE_SERVER_ROLE == "author":
    SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]["LicenseActivationStatusEnum"] = (
        "apps.licensing.models.LICENSE_ACTIVATION_STATUS_CHOICES"
    )
