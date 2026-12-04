from .base import *  # noqa: F403

DEBUG = env_bool("DJANGO_DEBUG", True)  # noqa: F405
ALLOWED_HOSTS = ALLOWED_HOSTS or ["localhost", "127.0.0.1", "testserver"]  # noqa: F405
LICENSE_SERVER_ROLE = env_value("LICENSE_SERVER_ROLE", "customer")  # noqa: F405
