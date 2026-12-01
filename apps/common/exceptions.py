from django.core.exceptions import ValidationError as ModelValidationError
from django.db import IntegrityError
from redis.exceptions import RedisError
from rest_framework.exceptions import ValidationError
from rest_framework.views import exception_handler

from .api_cache import CacheBusy

ERROR_CODES = {
    400: "validation_error",
    401: "authentication_failed",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    429: "rate_limited",
    503: "service_unavailable",
}


def api_exception_handler(exception, context):
    if isinstance(exception, RedisError):
        exception = CacheBusy()
    if isinstance(exception, ModelValidationError):
        exception = ValidationError(
            exception.message_dict
            if hasattr(exception, "message_dict")
            else exception.messages
        )
    elif isinstance(exception, IntegrityError):
        exception = ValidationError(
            "The requested change conflicts with an existing record or constraint."
        )
    response = exception_handler(exception, context)

    if response is None:
        return None

    response.data = {
        "status": "error",
        "error": {
            "code": ERROR_CODES.get(response.status_code, "api_error"),
            "details": response.data,
        },
    }
    return response
