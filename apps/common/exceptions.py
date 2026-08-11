from rest_framework.views import exception_handler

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
