from .base import *  # noqa: F403

DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]
LICENSE_SERVER_ROLE = os.getenv("LICENSE_SERVER_ROLE", "author")  # noqa: F405
